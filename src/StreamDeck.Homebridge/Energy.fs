/// Energy meter: watts, volts, amps and kWh of a plug that measures power.
/// Homebridge UI's API leaves out the Eve power characteristics plugins use for this, so
/// the readings come from the helper on the Homebridge Mac (tools/nowplaying-helper,
/// GET /power), which reads them from the bridge itself.
module StreamDeck.Homebridge.Energy

open Fable.Core
open Fable.Core.JsInterop

/// The readings, in display order.
let readingKeys = [| "W"; "V"; "A"; "kWh" |]

let readingName(key: string) =
    match key with
    | "W" -> "Power (W)"
    | "V" -> "Voltage (V)"
    | "A" -> "Current (A)"
    | "kWh" -> "Energy (kWh)"
    | other -> other

type Power = {
    /// The plug's name, when the helper reads the plug itself.
    Name: string option
    /// Whether the plug is switched on. None: the plug does not say.
    On: bool option
    Watts: float option
    Volts: float option
    Amps: float option
    Kwh: float option
}

/// What the helper said: readings, or why there are none.
type Fetched =
    | Readings of Power
    | NoReadings
    | HelperOffline of string

[<Import("fetchPower", "./EnergyCanvas.js")>]
let private fetchPowerJs(helperUrl: string, query: string) : JS.Promise<obj> = jsNative

let private field (o: obj) (name: string) : float option =
    let v: obj = o?(name)

    match v with
    | :? float as f when not(System.Double.IsNaN f) -> Some f
    | _ -> None

/// query: device=<helper plug id>, or bridge=<ip:port>&aid=<n> for a Homebridge accessory.
let fetchPower (helperUrl: string) (query: string) =
    async {
        let! result = fetchPowerJs(helperUrl, query) |> Async.AwaitPromise
        let error: obj = result?error

        match error with
        | :? string as e when e <> "" -> return HelperOffline e
        | _ ->
            let name: obj = result?name

            let power = {
                Name =
                    match name with
                    | :? string as n when n <> "" -> Some n
                    | _ -> None
                On =
                    match result?on: obj with
                    | :? bool as b -> Some b
                    | _ -> None
                Watts = field result "watts"
                Volts = field result "volts"
                Amps = field result "amps"
                Kwh = field result "kwh"
            }

            if
                power.Watts.IsNone
                && power.Volts.IsNone
                && power.Amps.IsNone
                && power.Kwh.IsNone
            then
                return NoReadings
            else
                return Readings power
    }

/// Fills a missing reading from the other two with P = V × I. Filled values are marked computed.
let complete(p: Power) : Map<string, float * bool> =
    let measured key value =
        value |> Option.map(fun v -> key, (v, false))

    let computed key value =
        value |> Option.map(fun v -> key, (v, true))

    let watts =
        match p.Watts, p.Volts, p.Amps with
        | Some w, _, _ -> measured "W" (Some w)
        | None, Some v, Some a -> computed "W" (Some(v * a))
        | _ -> None

    let volts =
        match p.Volts, p.Watts, p.Amps with
        | Some v, _, _ -> measured "V" (Some v)
        | None, Some w, Some a when a > 0.0 -> computed "V" (Some(w / a))
        | _ -> None

    let amps =
        match p.Amps, p.Watts, p.Volts with
        | Some a, _, _ -> measured "A" (Some a)
        | None, Some w, Some v when v > 0.0 -> computed "A" (Some(w / v))
        | _ -> None

    [ watts; volts; amps; measured "kWh" p.Kwh ]
    |> List.choose id
    |> Map.ofList

/// Adds up several plugs: watts, amps and kWh summed, volts averaged. Each plug's missing
/// reading is filled in with P = V × I first. A value that some plugs could not give (so
/// covers only part of the list), or that was calculated, is marked computed (≈).
let total(powers: Power list) : Map<string, float * bool> =
    let each = powers |> List.map complete
    let count = List.length each

    let combine (key: string) (average: bool) =
        let values = each |> List.choose(Map.tryFind key)

        if values.IsEmpty then
            None
        else
            let sum = values |> List.sumBy fst
            let value = if average then sum / float values.Length else sum
            let partial = values.Length < count && not average
            Some(key, (value, partial || values |> List.exists snd))

    [ combine "W" false; combine "V" true; combine "A" false; combine "kWh" false ]
    |> List.choose id
    |> Map.ofList

[<Emit("($0).toFixed($1)")>]
let private toFixed (value: float) (digits: int) : string = jsNative

/// Display text for one reading.
let format (key: string) (value: float) =
    match key with
    | "W" -> toFixed value (if abs value < 10.0 then 1 else 0)
    | "V" -> toFixed value 0
    | "A" -> toFixed value (if abs value < 10.0 then 2 else 1)
    | _ ->
        toFixed
            value
            (if abs value < 100.0 then 2
             elif abs value < 1000.0 then 1
             else 0)

/// One plug the helper can read.
type PowerDevice = {
    Id: string
    Name: string
    Kind: string
}

[<Import("fetchPowerDevices", "./EnergyCanvas.js")>]
let private fetchPowerDevicesJs(helperUrl: string, rescan: bool) : JS.Promise<obj> = jsNative

/// The plugs the helper can read, or why the list is not available.
let fetchPowerDevices (helperUrl: string) (rescan: bool) : Async<Result<PowerDevice[], string>> =
    async {
        let! result = fetchPowerDevicesJs(helperUrl, rescan) |> Async.AwaitPromise
        let error: obj = result?error

        match error with
        | :? string as e when e <> "" -> return Error e
        | _ ->
            let devices: obj[] = result?devices

            return
                devices
                |> Array.map(fun d -> {
                    Id = d?id
                    Name = d?name
                    Kind = d?kind
                })
                |> Ok
    }

/// Changes whenever the image for this model would change.
[<Import("signature", "./EnergyCanvas.js")>]
let signature(model: obj) : string = jsNative

/// 200 x 100 PNG data URL for the Stream Deck+ dial strip.
[<Import("renderDial", "./EnergyCanvas.js")>]
let renderDial(model: obj) : string = jsNative

/// 144 x 144 PNG data URL for a key.
[<Import("renderKey", "./EnergyCanvas.js")>]
let renderKey(model: obj) : string = jsNative
