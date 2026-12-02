/// TV inputs as Homebridge UI's API exposes them: a Television service, plus one
/// InputSource service per input on the same accessory (same bridge username and aid).
/// Switching input means writing the input's Identifier to the TV's ActiveIdentifier.
module StreamDeck.Homebridge.TvInputs

open StreamDeck.Homebridge.Client

type TvInput = { Identifier: int; Name: string }

type Tv = {
    UniqueId: string
    Name: string
    IsOn: bool
    /// None when the TV is off, or shows something that is not one of its inputs
    /// (webOS reports 999999 then).
    ActiveIdentifier: int option
    Inputs: TvInput list
}

let private value (service: AccessoryDetails) (characteristicType: string) =
    service.serviceCharacteristics
    |> Array.tryFind(fun ch -> ch.``type`` = characteristicType)
    |> Option.bind(fun ch -> ch.value)
    |> Option.filter(fun v -> not(isNull v))

let private number(v: obj) =
    match v with
    | :? float as f -> Some(int f)
    | :? bool as b -> Some(if b then 1 else 0)
    | _ -> None

let private text(v: obj) =
    match v with
    | :? string as s when s.Trim() <> "" -> Some s
    | _ -> None

let isTelevision(service: AccessoryDetails) =
    service.``type`` = "Television"

/// webOS TV publishes about 45 placeholder inputs (not configured, hidden).
/// Only configured inputs that are shown in the Home app's input list are real.
let private isUsable(service: AccessoryDetails) =
    let configured =
        value service "IsConfigured"
        |> Option.bind number
        |> Option.defaultValue 1

    let shown =
        value service "CurrentVisibilityState"
        |> Option.bind number
        |> Option.defaultValue 0

    configured = 1 && shown = 0

/// The TV's usable inputs, in the TV's own order (by Identifier).
let inputsOf (tv: AccessoryDetails) (services: AccessoryDetails seq) =
    services
    |> Seq.filter(fun s ->
        s.``type`` = "InputSource"
        && s.instance.username = tv.instance.username
        && s.aid = tv.aid
        && isUsable s)
    |> Seq.choose(fun s ->
        value s "Identifier"
        |> Option.bind number
        |> Option.map(fun identifier -> {
            Identifier = identifier
            Name =
                value s "ConfiguredName"
                |> Option.bind text
                |> Option.defaultValue s.serviceName
        }))
    |> Seq.distinctBy(fun input -> input.Identifier)
    |> Seq.sortBy(fun input -> input.Identifier)
    |> Seq.toList

let private toTv (services: AccessoryDetails[]) (tv: AccessoryDetails) =
    let inputs = inputsOf tv services
    let isOn = value tv "Active" |> Option.bind number = Some 1

    let active =
        value tv "ActiveIdentifier"
        |> Option.bind number
        |> Option.filter(fun identifier ->
            isOn
            && inputs |> List.exists(fun input -> input.Identifier = identifier))

    {
        UniqueId = tv.uniqueId
        Name =
            value tv "ConfiguredName"
            |> Option.bind text
            |> Option.defaultValue tv.serviceName
        IsOn = isOn
        ActiveIdentifier = active
        Inputs = inputs
    }

/// Every TV in the accessory list, by the Television service's uniqueId.
let ofAccessories(services: AccessoryDetails[]) : Map<string, Tv> =
    services
    |> Array.filter isTelevision
    |> Array.map(fun tv -> tv.uniqueId, toTv services tv)
    |> Map.ofArray

/// All of the TV's inputs, in the action's order (inputs it does not list follow in the
/// TV's order) and with the names the action gives them.
let arranged (setting: Domain.ActionSetting) (tv: Tv) =
    let names = setting.InputNames |> Option.defaultValue [||]

    let renamed =
        tv.Inputs
        |> List.map(fun input ->
            match names |> Array.tryFind(fun n -> n.Id = input.Identifier) with
            | Some n when n.Name.Trim() <> "" -> { input with Name = n.Name.Trim() }
            | _ -> input)

    match setting.InputOrder with
    | Some order ->
        // Stable sort: inputs missing from the order keep the TV's order, after the others.
        renamed
        |> List.sortBy(fun input ->
            Array.tryFindIndex ((=) input.Identifier) order
            |> Option.defaultValue System.Int32.MaxValue)
    | None -> renamed

/// The inputs this action shows: the ones ticked in its settings, in its order.
/// Nothing ticked (or none left) means all of them.
let selected (setting: Domain.ActionSetting) (tv: Tv) =
    let all = arranged setting tv

    match setting.InputIds with
    | Some ids ->
        match all |> List.filter(fun input -> Array.contains input.Identifier ids) with
        | [] -> all
        | inputs -> inputs
    | None -> all
