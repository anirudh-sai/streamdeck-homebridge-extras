/// An air conditioner as Homebridge UI's API exposes it: a HeaterCooler service, plus the
/// services the plugin puts on the same accessory (same bridge username and aid).
/// homebridge-lg-thinq adds a Fanv2 (auto fan), a Lightbulb (the unit's display), a
/// Jet Mode switch and one switch per operating-mode button (Cool, Dry, Fan, Diet...).
module StreamDeck.Homebridge.Climate

open Fable.Core
open StreamDeck.Homebridge.Client

/// What a model can do, and what LG calls it. Homebridge does not say which modes a
/// unit has, so known models are listed here; anything else gets the generic profile.
type AcProfile = {
    /// Shown in the action's settings, e.g. "LG US-Q19KWZE3".
    Description: string
    /// False for cooling-only units: no Heat or Auto, the set temperature is the cooling one.
    CanHeat: bool
    /// Name for the Jet switch (LG India: Viraat).
    JetLabel: string
    /// Name for the swing toggle. One HomeKit toggle drives all the louvres it controls.
    SwingLabel: string
    /// Display names for mode switches, by the switch's own name (lower case).
    ModeLabels: Map<string, string>
    /// The order a double tap steps through the modes: mode switch names (lower case),
    /// and "jet" for the Jet switch. Empty: the mode switches as Homebridge lists them, then Jet.
    ModeOrder: string list
}

let private genericProfile = {
    Description = "Generic AC"
    CanHeat = true
    JetLabel = "Jet"
    SwingLabel = "Swing"
    ModeLabels = Map.empty
    ModeOrder = []
}

/// LG India 1.5 t split, US-Q19KWZE3 (Homebridge model USNQ19KWZE3.AMLG): cooling only,
/// modes Cool / Dry / Fan / Diet Cool as switches, Viraat (Jet), 4-way swing on one toggle.
let private lgQ19kwze3 = {
    Description = "LG US-Q19KWZE3 (cooling only)"
    CanHeat = false
    JetLabel = "Viraat"
    SwingLabel = "4-way swing"
    ModeLabels = Map [ "diet", "Diet Cool" ]
    ModeOrder = [ "cool"; "dry"; "jet"; "diet"; "fan" ]
}

let profileFor(model: string option) =
    match model with
    | Some m when m.ToUpper().Contains "Q19KWZE3" -> lgQ19kwze3
    | _ -> genericProfile

/// Which services make up one AC. Values are read from the characteristics cache at
/// draw time, so values set from the Stream Deck show at once.
type AcLayout = {
    /// The HeaterCooler service: power, mode, set temperatures, fan speed, swing.
    UniqueId: string
    Name: string
    Profile: AcProfile
    /// Fanv2 on the same accessory: TargetFanState 1 means the fan speed is automatic.
    FanId: string option
    /// Lightbulb on the same accessory: the unit's display light.
    LightId: string option
    /// Switch named "Jet...".
    JetId: string option
    /// Every other switch on the accessory (LG: the mode buttons), as uniqueId and name.
    Switches: (string * string) list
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

let isAc(service: AccessoryDetails) =
    service.``type`` = "HeaterCooler"

let private layoutOf (services: AccessoryDetails[]) (ac: AccessoryDetails) =
    let siblings =
        services
        |> Array.filter(fun s ->
            s.uniqueId <> ac.uniqueId
            && s.aid = ac.aid
            && s.instance.username = ac.instance.username)

    let first serviceType =
        siblings
        |> Array.tryFind(fun s -> s.``type`` = serviceType)
        |> Option.map(fun s -> s.uniqueId)

    let switches = siblings |> Array.filter(fun s -> s.``type`` = "Switch")

    let isJet(s: AccessoryDetails) =
        (nameOf s).Trim().ToLower().StartsWith "jet"

    {
        UniqueId = ac.uniqueId
        Name = nameOf ac
        Profile =
            ac.accessoryInformation
            |> Option.bind(fun info -> info.Model)
            |> profileFor
        FanId = first "Fanv2"
        LightId = first "Lightbulb"
        JetId = switches |> Array.tryFind isJet |> Option.map(fun s -> s.uniqueId)
        Switches =
            switches
            |> Array.filter(isJet >> not)
            |> Array.map(fun s -> s.uniqueId, nameOf s)
            |> List.ofArray
    }

/// Every AC in the accessory list, by HeaterCooler uniqueId.
let layoutsOf(services: AccessoryDetails[]) : Map<string, AcLayout> =
    services
    |> Array.filter isAc
    |> Array.map(fun ac -> ac.uniqueId, layoutOf services ac)
    |> Map.ofArray

type Characteristics = Map<string * string, AccessoryServiceCharacteristic>

let number (characteristics: Characteristics) (uniqueId: string) (characteristicType: string) =
    characteristics
    |> Map.tryFind(uniqueId, characteristicType)
    |> Option.bind(fun ch -> ch.value)
    |> Option.bind(fun v ->
        match v with
        | :? float as f -> Some f
        | :? bool as b -> Some(if b then 1.0 else 0.0)
        | _ -> None)

let private isOn characteristics uniqueId characteristicType =
    number characteristics uniqueId characteristicType
    |> Option.map(fun v -> v = 1.0)

/// Names of switches that act as operating modes (LG's mode buttons).
let private modeNames =
    set [ "cool"; "heat"; "dry"; "fan"; "auto"; "diet"; "eco"; "energy saving" ]

let isModeSwitch(name: string) =
    modeNames.Contains(name.Trim().ToLower())

/// Set temperature limits and the characteristic that holds the set temperature in the
/// current mode: heating threshold in Heat, cooling threshold otherwise.
let targetCharacteristic (characteristics: Characteristics) (layout: AcLayout) =
    match number characteristics layout.UniqueId "TargetHeaterCoolerState" with
    | Some 1.0 when layout.Profile.CanHeat -> "HeatingThresholdTemperature"
    | _ -> "CoolingThresholdTemperature"

/// A mode switch's display name: LG's name where the profile has one.
let switchLabel (layout: AcLayout) (name: string) =
    layout.Profile.ModeLabels
    |> Map.tryFind(name.Trim().ToLower())
    |> Option.defaultValue name

let temperatureRange (characteristics: Characteristics) (layout: AcLayout) =
    let key = layout.UniqueId, targetCharacteristic characteristics layout

    match characteristics |> Map.tryFind key with
    | Some ch -> float(ch.minValue |> Option.defaultValue 16), float(ch.maxValue |> Option.defaultValue 30)
    | None -> 16.0, 30.0

/// Highest fan speed the AC reports (homebridge-lg-thinq: 5).
let maxFanSpeed (characteristics: Characteristics) (layout: AcLayout) =
    match characteristics |> Map.tryFind(layout.UniqueId, "RotationSpeed") with
    | Some ch -> ch.maxValue |> Option.defaultValue 100
    | None -> 100

/// What the AC is doing now, for drawing.
type AcView = {
    Name: string
    IsOn: bool
    /// Cool, Heat, Auto, or the name of the mode switch that is on (Dry, Fan, Diet...).
    Mode: string
    Target: float option
    Room: float option
    FanSpeed: float option
    FanMax: int
    FanAuto: bool option
    Swing: bool option
    SwingLabel: string
    Jet: bool option
    JetLabel: string
    Light: bool option
    /// Every switch other than Jet: uniqueId, display name, on.
    Switches: (string * string * bool) list
}

let view (characteristics: Characteristics) (layout: AcLayout) : AcView =
    let id = layout.UniqueId

    let switches =
        layout.Switches
        |> List.map(fun (switchId, name) ->
            switchId, switchLabel layout name, isOn characteristics switchId "On" = Some true)

    let modeFromState =
        match number characteristics id "TargetHeaterCoolerState" with
        | Some 0.0 when layout.Profile.CanHeat -> "Auto"
        | Some 1.0 when layout.Profile.CanHeat -> "Heat"
        | _ -> "Cool"

    let jetOn =
        layout.JetId
        |> Option.exists(fun jetId -> isOn characteristics jetId "On" = Some true)

    let hasModeSwitches = layout.Switches |> List.exists(snd >> isModeSwitch)

    // The discrete switches (Cool, Dry, Fan, Jet, Diet) are the truth: the HeaterCooler's own
    // mode is used only for an AC that has no mode switches. Viraat (Jet) is a mode of its own.
    let mode =
        if jetOn then
            layout.Profile.JetLabel
        else
            match
                layout.Switches
                |> List.tryFind(fun (switchId, name) ->
                    isModeSwitch name && isOn characteristics switchId "On" = Some true)
            with
            | Some(_, name) -> switchLabel layout name
            | None when hasModeSwitches -> "—"
            | None -> modeFromState

    {
        Name = layout.Name
        IsOn = isOn characteristics id "Active" = Some true
        Mode = mode
        Target = number characteristics id (targetCharacteristic characteristics layout)
        Room = number characteristics id "CurrentTemperature"
        FanSpeed = number characteristics id "RotationSpeed"
        FanMax = maxFanSpeed characteristics layout
        FanAuto =
            layout.FanId
            |> Option.bind(fun fanId -> number characteristics fanId "TargetFanState")
            |> Option.map(fun v -> v = 1.0)
        Swing = isOn characteristics id "SwingMode"
        SwingLabel = layout.Profile.SwingLabel
        Jet =
            layout.JetId
            |> Option.bind(fun jetId -> isOn characteristics jetId "On")
        JetLabel = layout.Profile.JetLabel
        Light =
            layout.LightId
            |> Option.bind(fun lightId -> isOn characteristics lightId "On")
        Switches = switches
    }

/// Changes whenever the image for this model would change.
[<Import("signature", "./AcCanvas.js")>]
let signature(model: obj) : string = jsNative

/// 200 x 100 PNG data URL for the Stream Deck+ dial strip.
[<Import("renderDial", "./AcCanvas.js")>]
let renderDial(model: obj) : string = jsNative

/// 144 x 144 PNG data URL for a key.
[<Import("renderKey", "./AcCanvas.js")>]
let renderKey(model: obj) : string = jsNative
