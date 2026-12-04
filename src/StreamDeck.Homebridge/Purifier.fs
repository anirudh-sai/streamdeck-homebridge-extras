/// An air purifier as Homebridge UI's API exposes it: an AirPurifier service, plus the
/// switches and air quality sensor the plugin publishes next to it.
/// homebridge-dyson-pure-cool (Dyson HushJet Purifier Compact) puts the AirPurifier on one
/// accessory, "<name> Continuous Monitoring", "<name> Night Mode" and "<name> Auto Mode"
/// switches on another, and "<name> Air Quality" on a third, all on the same bridge.
module StreamDeck.Homebridge.Purifier

open Fable.Core
open StreamDeck.Homebridge.Client

/// Which services make up one purifier. Values are read from the characteristics cache at
/// draw time, so values set from the Stream Deck show at once.
type PurifierLayout = {
    /// The AirPurifier service: power, auto/manual, fan speed, filter, and (Dyson) PM values.
    UniqueId: string
    Name: string
    /// Night (sleep) mode switch: quieter fan, dimmed display.
    NightId: string option
    /// Continuous monitoring switch: keeps sensing air quality while the purifier is off.
    MonitoringId: string option
    /// Auto mode switch, if the plugin exposes one besides TargetAirPurifierState.
    AutoId: string option
    /// AirQualitySensor service: rating, PM2.5 and PM10.
    SensorId: string option
}

let private text (service: AccessoryDetails) (characteristicType: string) =
    service.serviceCharacteristics
    |> Array.tryFind(fun ch -> ch.``type`` = characteristicType)
    |> Option.bind(fun ch -> ch.value)
    |> Option.bind(fun v ->
        match v with
        | :? string as s when s.Trim() <> "" -> Some s
        | _ -> None)

let private nameOf(service: AccessoryDetails) =
    text service "ConfiguredName"
    |> Option.defaultValue service.serviceName

let isPurifier(service: AccessoryDetails) =
    service.``type`` = "AirPurifier"

let private layoutOf (services: AccessoryDetails[]) (purifier: AccessoryDetails) =
    let name = nameOf purifier
    let prefix = name.Trim().ToLower()

    let manufacturer(s: AccessoryDetails) =
        s.accessoryInformation |> Option.bind(fun info -> info.Manufacturer)

    // Same accessory, or (Dyson) another accessory on the same bridge, from the same maker,
    // whose name starts with the purifier's name.
    let related =
        services
        |> Array.filter(fun s ->
            s.uniqueId <> purifier.uniqueId
            && s.instance.username = purifier.instance.username
            && (s.aid = purifier.aid
                || (manufacturer s = manufacturer purifier
                    && (nameOf s).Trim().ToLower().StartsWith prefix)))

    let switchWith(words: string list) =
        related
        |> Array.tryFind(fun s ->
            s.``type`` = "Switch"
            && (let n = (nameOf s).ToLower()
                words |> List.exists(fun w -> n.Contains w)))
        |> Option.map(fun s -> s.uniqueId)

    {
        UniqueId = purifier.uniqueId
        Name = name
        NightId = switchWith [ "night"; "sleep" ]
        MonitoringId = switchWith [ "continuous"; "monitor" ]
        AutoId = switchWith [ "auto" ]
        SensorId =
            related
            |> Array.tryFind(fun s -> s.``type`` = "AirQualitySensor")
            |> Option.map(fun s -> s.uniqueId)
    }

/// Every purifier in the accessory list, by AirPurifier uniqueId.
let layoutsOf(services: AccessoryDetails[]) : Map<string, PurifierLayout> =
    services
    |> Array.filter isPurifier
    |> Array.map(fun p -> p.uniqueId, layoutOf services p)
    |> Map.ofArray

type Characteristics = Map<string * string, AccessoryServiceCharacteristic>

let number (characteristics: Characteristics) (uniqueId: string) (characteristicType: string) =
    Climate.number characteristics uniqueId characteristicType

/// Fan speed scale: HomeKit percent in steps (Dyson: 0-100 in 10s), shown as levels 1-10.
let speedStep (characteristics: Characteristics) (layout: PurifierLayout) =
    match characteristics |> Map.tryFind(layout.UniqueId, "RotationSpeed") with
    | Some ch ->
        let step = ch.minStep |> Option.defaultValue 10 |> max 1
        let top = ch.maxValue |> Option.defaultValue 100
        float step, max 1 (top / step)
    | None -> 10.0, 10

let isOn (characteristics: Characteristics) (layout: PurifierLayout) =
    number characteristics layout.UniqueId "Active" = Some 1.0

/// The fan speed in percent, when the purifier reports one.
let private speed (characteristics: Characteristics) (layout: PurifierLayout) =
    number characteristics layout.UniqueId "RotationSpeed"

/// Automatic fan speed. While on, the fan speed is the truth: the Dyson reports 0% in auto and
/// the level's percent otherwise, while its Auto switch and TargetAirPurifierState can lag or
/// disagree. Off (or no speed): the Auto Mode switch where there is one, else
/// TargetAirPurifierState 1.
let isAuto (characteristics: Characteristics) (layout: PurifierLayout) =
    match speed characteristics layout with
    | Some percent when isOn characteristics layout -> percent < 0.5
    | _ ->
        let switchOn =
            layout.AutoId |> Option.bind(fun id -> number characteristics id "On")

        match switchOn with
        | Some v -> v = 1.0
        | None -> number characteristics layout.UniqueId "TargetAirPurifierState" = Some 1.0

/// The next single command that moves the purifier towards auto (or a manual level), or
/// None when it is there. The Auto Mode switch is set first, then TargetAirPurifierState,
/// then the speed. One at a time: the Dyson drops commands under a second apart.
let nextCommand (characteristics: Characteristics) (layout: PurifierLayout) (auto: bool) (level: int) =
    let wanted = if auto then 1.0 else 0.0

    let switchState =
        layout.AutoId
        |> Option.bind(fun id -> number characteristics id "On" |> Option.map(fun v -> id, v))

    match switchState with
    | Some(id, v) when v <> wanted -> Some(id, "On", wanted)
    | _ ->
        match number characteristics layout.UniqueId "TargetAirPurifierState" with
        | Some v when v <> wanted -> Some(layout.UniqueId, "TargetAirPurifierState", wanted)
        | _ when auto ->
            // The switch and state say auto, but a fan speed above 0% means it is not:
            // set auto again (through the switch where there is one).
            match speed characteristics layout with
            | Some percent when percent >= 0.5 && isOn characteristics layout ->
                match layout.AutoId with
                | Some id -> Some(id, "On", 1.0)
                | None -> Some(layout.UniqueId, "TargetAirPurifierState", 1.0)
            | _ -> None
        | _ ->
            let step, _ = speedStep characteristics layout
            let speed = float level * step

            match number characteristics layout.UniqueId "RotationSpeed" with
            | Some v when abs(v - speed) < 0.5 -> None
            | _ -> Some(layout.UniqueId, "RotationSpeed", speed)

/// Manual fan level (1 to top), or None in auto (0%) or without data.
let level (characteristics: Characteristics) (layout: PurifierLayout) =
    let step, top = speedStep characteristics layout

    speed characteristics layout
    |> Option.filter(fun v -> v >= 0.5)
    |> Option.map(fun v -> int(System.Math.Round(v / step)) |> max 1 |> min top)

let private switchOn (characteristics: Characteristics) (id: string option) =
    id
    |> Option.bind(fun id -> number characteristics id "On" |> Option.map(fun v -> v = 1.0))

/// A reading from the air quality sensor, or from the purifier itself when there is no sensor.
let reading (characteristics: Characteristics) (layout: PurifierLayout) (characteristicType: string) =
    let tryOn id =
        characteristics
        |> Map.tryFind(id, characteristicType)
        |> Option.filter(fun ch -> ch.value.IsSome)

    let ch =
        match layout.SensorId |> Option.bind tryOn with
        | Some ch -> Some ch
        | None -> tryOn layout.UniqueId

    ch
    |> Option.map Readout.describe
    |> Option.defaultValue Readout.noData

/// What the purifier is doing now, for drawing.
type PurifierView = {
    Name: string
    IsOn: bool
    Auto: bool
    Level: int option
    Top: int
    Night: bool option
    Monitoring: bool option
    /// Overall rating: the sensor's, unless PM2.5 or PM10 is worse (as on the Air Quality strip).
    Rating: string
    RatingColor: string
    Pm25: Readout.Reading
    Pm10: Readout.Reading
    FilterLife: float option
    FilterChange: bool
}

let view (characteristics: Characteristics) (layout: PurifierLayout) : PurifierView =
    let quality = reading characteristics layout "AirQuality"
    let pm25 = reading characteristics layout "PM2_5Density"
    let pm10 = reading characteristics layout "PM10Density"
    let worstPm = [ pm25.Level; pm10.Level ] |> List.maxBy Readout.severity

    let rating, ratingColor =
        if
            Readout.severity quality.Level > 0
            && Readout.severity quality.Level >= Readout.severity worstPm
        then
            quality.Text, Readout.levelColor quality.Level
        elif Readout.severity worstPm > 0 then
            Readout.levelName worstPm, Readout.levelColor worstPm
        else
            "No data", Readout.levelColor Readout.Level.NoData

    {
        Name = layout.Name
        IsOn = isOn characteristics layout
        Auto = isAuto characteristics layout
        Level = level characteristics layout
        Top = snd(speedStep characteristics layout)
        Night = switchOn characteristics layout.NightId
        Monitoring = switchOn characteristics layout.MonitoringId
        Rating = rating
        RatingColor = ratingColor
        Pm25 = pm25
        Pm10 = pm10
        FilterLife = number characteristics layout.UniqueId "FilterLifeLevel"
        FilterChange = number characteristics layout.UniqueId "FilterChangeIndication" = Some 1.0
    }

/// Info pages the strip cycles through on a tap, like the purifier's own info button.
let pageCount = 3

/// The air page (rating, PM2.5 and PM10), among the info pages.
let airPage = 1

/// The higher of PM2.5 and PM10 (µg/m³), from the air quality sensor or the purifier itself.
let pmHigh (characteristics: Characteristics) (layout: PurifierLayout) =
    [ "PM2_5Density"; "PM10Density" ]
    |> List.choose(fun t ->
        match layout.SensorId |> Option.bind(fun id -> number characteristics id t) with
        | Some v -> Some v
        | None -> number characteristics layout.UniqueId t)
    |> function
        | [] -> None
        | values -> Some(List.max values)

/// PM2.5 alone (the number the purifier's home screen shows).
let pm25 (characteristics: Characteristics) (layout: PurifierLayout) =
    match
        layout.SensorId
        |> Option.bind(fun id -> number characteristics id "PM2_5Density")
    with
    | Some v -> Some v
    | None -> number characteristics layout.UniqueId "PM2_5Density"

/// Changes whenever the image for this model would change.
[<Import("signature", "./PurifierCanvas.js")>]
let signature(model: obj) : string = jsNative

/// 200 x 100 PNG data URL for the Stream Deck+ dial strip.
[<Import("renderDial", "./PurifierCanvas.js")>]
let renderDial(model: obj) : string = jsNative

/// 144 x 144 PNG data URL for a key.
[<Import("renderKey", "./PurifierCanvas.js")>]
let renderKey(model: obj) : string = jsNative
