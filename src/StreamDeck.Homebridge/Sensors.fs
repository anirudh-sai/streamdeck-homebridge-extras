/// Sensors: temperature / humidity and door (contact) sensors paired with a Tapo hub (H100,
/// H110...). They are Matter or HomeKit only on the Homebridge side, so the helper on the
/// Homebridge Mac (tools/nowplaying-helper, GET /sensors) reads them through the hub.
/// The widget shows the climate of the picked sensors, and when a picked door is open,
/// that instead.
module StreamDeck.Homebridge.Sensors

open System
open Fable.Core
open Fable.Core.JsInterop

type Sensor = {
    Id: string
    Name: string
    /// "climate" (temperature and humidity) or "contact" (door / window).
    Kind: string
    Temp: float option
    /// "celsius" or "fahrenheit".
    Unit: string
    Humidity: float option
    Open: bool option
    /// Motion sensors: detecting now.
    Motion: bool option
    /// Motion sensors: when the helper last saw motion (epoch seconds), if it has.
    LastMotion: float option
    Online: bool
    LowBattery: bool
    /// Where the helper reads it: the Tapo hub's name, or "Tuya cloud".
    Hub: string
}

[<Import("fetchSensors", "./SensorsCanvas.js")>]
let private fetchJs(helperUrl: string, fresh: bool) : JS.Promise<obj> = jsNative

let private number(value: obj) : float option =
    match value with
    | :? float as f when not(Double.IsNaN f) -> Some f
    | _ -> None

/// The sensors the helper reads, or why there are none.
let fetch (helperUrl: string) (fresh: bool) : Async<Result<Sensor[], string>> =
    async {
        let! result = fetchJs(helperUrl, fresh) |> Async.AwaitPromise
        let error: obj = result?error

        match error with
        | :? string as e when e <> "" -> return Error e
        | _ ->
            let sensors: obj[] = result?sensors

            return
                sensors
                |> Array.map(fun s -> {
                    Id = s?id
                    Name = s?name
                    Kind = s?kind
                    Temp = number s?temp
                    Unit =
                        (match s?unit: obj with
                         | :? string as u -> u
                         | _ -> "celsius")
                    Humidity = number s?humidity
                    Open =
                        match s?``open``: obj with
                        | :? bool as b -> Some b
                        | _ -> None
                    Motion =
                        match s?motion: obj with
                        | :? bool as b -> Some b
                        | _ -> None
                    LastMotion = number s?lastMotion
                    Online =
                        match s?online: obj with
                        | :? bool as b -> b
                        | _ -> true
                    LowBattery =
                        match s?lowBattery: obj with
                        | :? bool as b -> b
                        | _ -> false
                    Hub =
                        match s?hub: obj with
                        | :? string as h -> h
                        | _ -> ""
                })
                |> Ok
    }

[<Emit("($0).toFixed(1)")>]
let private oneDecimal(value: float) : string = jsNative

/// Seconds each page of a long list of sensors stays on screen.
let pageSeconds = 5.0

/// How the air feels, from temperature (°C, or °F when fahrenheit) and relative humidity:
/// a label and its colour, in the style of the air quality ratings.
let comfort (fahrenheit: bool) (temp: float) (humidity: float option) =
    let c = if fahrenheit then (temp - 32.0) * 5.0 / 9.0 else temp

    if c >= 30.0 then
        "Hot", "#ef5350"
    elif c >= 27.0 then
        "Warm", "#ffb300"
    elif c < 18.0 then
        "Cold", "#4fc3f7"
    elif c < 24.0 then
        "Cool", "#81d4fa"
    else
        match humidity with
        | Some h when h >= 70.0 -> "Humid", "#4fc3f7"
        | Some h when h < 40.0 -> "Dry", "#ffb300"
        | _ -> "Comfortable", "#66bb6a"

/// Epoch seconds of a time (a JS Date underneath: its instant, whatever the time zone).
[<Emit("($0).getTime() / 1000")>]
let private epochOf(time: DateTime) : float = jsNative

/// "2m ago" from an epoch time.
let private ago (now: DateTime) (epoch: float) =
    let seconds = epochOf now - epoch

    if seconds < 60.0 then "just now"
    elif seconds < 3600.0 then $"{int(seconds / 60.0)}m ago"
    elif seconds < 86400.0 then $"{int(seconds / 3600.0)}h ago"
    else $"{int(seconds / 86400.0)}d ago"

/// What to draw (the model for SensorsCanvas.js). picked: the sensors chosen in the settings,
/// in order. A picked door that is open takes the whole display; otherwise the climate
/// sensors are listed, perPage at a time, paging by the clock. panel "motion" (a tap): the
/// motion sensors instead.
let model
    (panel: string)
    (title: string)
    (picked: Domain.PlugRef[])
    (names: Domain.PlugRef[])
    (perPage: int)
    (now: DateTime)
    (fetched: Result<Sensor[], string> option)
    : obj =
    let message text =
        box {|
            mode = "message"
            title = title
            message = text
            rows = [||]
            page = 0
            pages = 1
        |}

    if picked.Length = 0 then
        message "Pick sensors"
    else
        match fetched with
        | None -> message "Loading…"
        | Some(Error e) -> message e
        | Some(Ok all) ->
            let chosen =
                picked
                |> Array.choose(fun p ->
                    all
                    |> Array.tryFind(fun s -> s.Id = p.Id)
                    |> Option.map(fun s ->
                        match names |> Array.tryFind(fun n -> n.Id = s.Id) with
                        | Some n when n.Name.Trim() <> "" -> { s with Name = n.Name.Trim() }
                        | _ -> s))

            if chosen.Length = 0 then
                message "Sensors not found"
            else
                let page(rows: Sensor[]) =
                    let pages = max 1 ((rows.Length + perPage - 1) / perPage)
                    let page = int((now - DateTime(1970, 1, 1)).TotalSeconds / pageSeconds) % pages
                    pages, page, rows |> Array.skip(page * perPage) |> Array.truncate perPage

                let openDoors =
                    chosen
                    |> Array.filter(fun s -> s.Kind = "contact" && s.Open = Some true)

                let climates = chosen |> Array.filter(fun s -> s.Kind = "climate")
                let doors = chosen |> Array.filter(fun s -> s.Kind = "contact")
                let shut = doors.Length - openDoors.Length
                let motions = chosen |> Array.filter(fun s -> s.Kind = "motion")

                // An open door is the news on every panel but the motion, climate and humidity
                // ones.
                if
                    openDoors.Length > 0
                    && panel <> "motion"
                    && panel <> "climate"
                    && panel <> "humidity"
                then
                    let pages, page, shown = page openDoors

                    box {|
                        mode = "open"
                        title = title
                        message = ""
                        rows =
                            shown
                            |> Array.map(fun s -> box {| name = s.Name; low = s.LowBattery |})
                        openCount = openDoors.Length
                        shut = shut
                        page = page
                        pages = pages
                    |}
                elif
                    motions.Length > 0
                    && (panel = "motion" || climates.Length = 0 && doors.Length = 0)
                then
                    let pages, page, shown = page motions

                    box {|
                        mode = "motion"
                        title = title
                        message = ""
                        rows =
                            shown
                            |> Array.map(fun s ->
                                box {|
                                    name = s.Name
                                    active = s.Online && s.Motion = Some true
                                    stale = not s.Online
                                    ago =
                                        if not s.Online then
                                            "Offline"
                                        else
                                            match s.LastMotion with
                                            | Some t -> ago now t
                                            | None -> ""
                                    low = s.LowBattery
                                |})
                        activeCount =
                            motions
                            |> Array.filter(fun s -> s.Online && s.Motion = Some true)
                            |> Array.length
                        total = motions.Length
                        page = page
                        pages = pages
                    |}
                elif climates.Length = 0 || panel = "doors" && doors.Length > 0 then
                    box {|
                        mode = "closed"
                        title = title
                        message = ""
                        rows = [||]
                        shut = shut
                        low = doors |> Array.exists(fun s -> s.LowBattery)
                        page = 0
                        pages = 1
                    |}
                else
                    let pages, page, shown = page climates

                    let row(s: Sensor) =
                        let fahrenheit = s.Unit = "fahrenheit"

                        let label, color =
                            match s.Temp with
                            | Some t when s.Online -> comfort fahrenheit t s.Humidity
                            | _ -> "Offline", "#757575"

                        box {|
                            name = s.Name
                            temp =
                                match s.Temp with
                                | Some t -> oneDecimal t
                                | None -> "--"
                            tempUnit = if fahrenheit then "°F" else "°C"
                            humidity =
                                match s.Humidity with
                                | Some h -> string(int(Math.Round h)) + "%"
                                | None -> ""
                            humidityPct = s.Humidity |> Option.defaultValue 0.0
                            stale = not s.Online || s.Temp.IsNone
                            comfort = label
                            comfortColor = color
                            low = s.LowBattery
                        |}

                    box {|
                        mode = "climate"
                        // "humidity": a key showing the humidity as its big value.
                        focus = (if panel = "humidity" then "humidity" else "")
                        title = title
                        message = ""
                        rows = shown |> Array.map row
                        total = climates.Length
                        shut = shut
                        page = page
                        pages = pages
                    |}

/// Changes whenever the image for this model would change.
[<Import("signature", "./SensorsCanvas.js")>]
let signature(model: obj) : string = jsNative

/// 200 x 100 PNG data URL for the Stream Deck+ dial strip.
[<Import("renderDial", "./SensorsCanvas.js")>]
let renderDial(model: obj) : string = jsNative

/// 144 x 144 PNG data URL for a key.
[<Import("renderKey", "./SensorsCanvas.js")>]
let renderKey(model: obj) : string = jsNative

/// The mains supply panel (dial strip / key).
[<Import("renderSupplyDial", "./SensorsCanvas.js")>]
let renderSupplyDial(model: obj) : string = jsNative

[<Import("renderSupplyKey", "./SensorsCanvas.js")>]
let renderSupplyKey(model: obj) : string = jsNative
