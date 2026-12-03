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

/// What to draw (the model for SensorsCanvas.js). picked: the sensors chosen in the settings,
/// in order. A picked door that is open takes the whole display; otherwise the climate
/// sensors are listed, perPage at a time, paging by the clock.
let model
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

                if openDoors.Length > 0 then
                    let pages, page, shown = page openDoors

                    box {|
                        mode = "open"
                        title = title
                        message = ""
                        rows = shown |> Array.map(fun s -> box {| name = s.Name |})
                        page = page
                        pages = pages
                    |}
                elif climates.Length = 0 then
                    box {|
                        mode = "closed"
                        title = title
                        message = ""
                        rows = [||]
                        page = 0
                        pages = 1
                    |}
                else
                    let pages, page, shown = page climates

                    let row(s: Sensor) =
                        let fahrenheit = s.Unit = "fahrenheit"

                        box {|
                            name = s.Name
                            temp =
                                match s.Temp with
                                | Some t -> oneDecimal t + "°"
                                | None -> "–"
                            humidity =
                                match s.Humidity with
                                | Some h -> string(int(Math.Round h)) + "%"
                                | None -> ""
                            stale = not s.Online || s.Temp.IsNone
                            hot =
                                match s.Temp with
                                | Some t -> (if fahrenheit then t >= 86.0 else t >= 30.0)
                                | None -> false
                            low = s.LowBattery
                        |}

                    box {|
                        mode = "climate"
                        title = title
                        message = ""
                        rows = shown |> Array.map row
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
