/// TV Status: an LG webOS TV's power, current input, dynamic range (SDR / HDR / Dolby
/// Vision), Game Optimizer and tone mapping (HGIG), from the helper's /tv, which keeps a
/// connection to the TV. The signal format and ALLM are not readable over the network.
module StreamDeck.Homebridge.TvStatus

open Fable.Core
open Fable.Core.JsInterop

/// One of the TV's inputs (HDMI, AV), with the TV's own name for it.
type TvInput = {
    Id: string
    Label: string
    Connected: bool
}

type Tv = {
    Id: string
    Name: string
    Connected: bool
    /// The pairing prompt is waiting on the TV.
    Pairing: bool
    Error: string option
    On: bool
    ScreenOff: bool
    /// An input id (HDMI_2) or, for an app, its app id.
    Input: string option
    InputLabel: string option
    IsApp: bool
    Inputs: TvInput[]
    DynamicRange: string option
    GameOptimizer: bool option
    /// on, off or HGIG.
    ToneMapping: string option
    /// The picture mode as the TV names it internally (filmMaker, hdrGame, dolbyHdrCinemaBright).
    PictureMode: string option
    /// OLED Pixel Brightness (backlight on LCDs), 0-100, of the current picture mode.
    Backlight: float option
    /// The eARC setting: "on" or "off".
    EArc: string option
    /// Where the sound goes: tv_speaker, external_arc, external_optical, ...
    SoundOutput: string option
    /// The TV's own volume, 0-100.
    Volume: float option
    /// Muted (with the sound on eARC too: the TV passes the mute on).
    Muted: bool
    /// The Apple TV (from the helper's Now Playing connection): its app, and whether it is on
    /// (None: not known).
    AtvApp: string option
    AtvAppId: string option
    AtvOn: bool option
}

[<Import("fetchTvStatus", "./TvStatusCanvas.js")>]
let private fetchJs(helperUrl: string) : JS.Promise<obj> = jsNative

let private text (o: obj) (name: string) : string option =
    match o?(name): obj with
    | :? string as s when s <> "" -> Some s
    | _ -> None

let private flag (o: obj) (name: string) : bool option =
    match o?(name): obj with
    | :? bool as b -> Some b
    | _ -> None

let private parse(o: obj) : Tv =
    let inputs: obj[] =
        match o?inputs: obj with
        | :? (obj[]) as a -> a
        | _ -> [||]

    {
        Id = text o "id" |> Option.defaultValue ""
        Name = text o "name" |> Option.defaultValue "TV"
        Connected = flag o "connected" |> Option.defaultValue false
        Pairing = flag o "pairing" |> Option.defaultValue false
        Error = text o "error"
        On = flag o "on" |> Option.defaultValue false
        ScreenOff = flag o "screenOff" |> Option.defaultValue false
        Input = text o "input"
        InputLabel = text o "inputLabel"
        IsApp = text o "inputKind" = Some "app"
        Inputs =
            inputs
            |> Array.choose(fun i ->
                text i "id"
                |> Option.map(fun id -> {
                    Id = id
                    Label = text i "label" |> Option.defaultValue id
                    Connected = flag i "connected" |> Option.defaultValue false
                }))
        DynamicRange = text o "dynamicRange"
        GameOptimizer = flag o "gameOptimizer"
        ToneMapping = text o "toneMapping"
        PictureMode = text o "pictureMode"
        Backlight =
            match o?backlight: obj with
            | :? float as f -> Some f
            | _ -> None
        EArc = text o "eArc"
        SoundOutput = text o "soundOutput"
        Volume =
            match o?volume: obj with
            | :? float as f -> Some f
            | _ -> None
        Muted =
            match o?muted: obj with
            | :? bool as b -> b
            | _ -> false
        AtvApp =
            match o?appleTv: obj with
            | null -> None
            | atv -> text atv "app"
        AtvAppId =
            match o?appleTv: obj with
            | null -> None
            | atv -> text atv "appId"
        AtvOn =
            match o?appleTv: obj with
            | null -> None
            // Something playing means it's on: the Apple TV's power reading can stay "off"
            // after it wakes, which would hide its app.
            | atv when
                (match atv?playing: obj with
                 | :? bool as p -> p
                 | _ -> false)
                ->
                Some true
            | atv -> flag atv "on"
    }

/// Every TV the helper reads, or why there is no answer.
let fetch(helperUrl: string) : Async<Result<Tv[], string>> =
    async {
        let! result = fetchJs helperUrl |> Async.AwaitPromise

        match result?error: obj with
        | :? string as e when e <> "" -> return Error e
        | _ ->
            let tvs: obj[] =
                match result?tvs: obj with
                | :? (obj[]) as a -> a
                | _ -> [||]

            return Ok(tvs |> Array.map parse)
    }

/// The chosen TV, else the only (or first) one.
let pick (tvs: Tv[]) (id: string option) =
    match id with
    | Some id -> tvs |> Array.tryFind(fun tv -> tv.Id = id)
    | None -> Array.tryHead tvs

/// What to call the current input: the user's name for it, else the TV's.
let inputName (names: Domain.PlugRef[] option) (tv: Tv) =
    let own =
        match tv.Input, names with
        | Some id, Some names ->
            names
            |> Array.tryFind(fun n -> n.Id = id && n.Name.Trim() <> "")
            |> Option.map(fun n -> n.Name)
        | _ -> None

    own
    |> Option.orElse tv.InputLabel
    |> Option.orElse tv.Input
    |> Option.defaultValue ""

/// LG's internal picture mode names, as the TV menu shows them (without the HDR prefix).
let private knownModes =
    Map [
        "filmMaker", "Filmmaker"
        "game", "Game Optimizer"
        "cinema", "Cinema"
        "cinemaBright", "Cinema Home"
        "vivid", "Vivid"
        "standard", "Standard"
        "normal", "Standard"
        "eco", "Eco"
        "sports", "Sports"
        "expert1", "Expert (Bright)"
        "expert2", "Expert (Dark)"
        "darkAmazon", "Amazon Dark"
        "brightAmazon", "Amazon Bright"
        "external", "PC"
        "photo", "Photo"
        "personalized", "Personalized"
        "hdrEffect", "HDR Effect"
    ]

let private modePrefixes = [ "technicolorHdr"; "dolbyHdr"; "hdr"; "hlg" ]

/// "dolbyHdrCinemaBright" -> "Cinema Home". Unknown names are split at capitals.
let pictureModeName(mode: string) =
    let rest =
        modePrefixes
        |> List.tryFind(fun p -> mode.StartsWith p && mode.Length > p.Length)
        |> Option.map(fun p ->
            let r = mode.Substring p.Length
            string(System.Char.ToLower r.[0]) + r.Substring 1)
        |> Option.defaultValue mode

    match knownModes |> Map.tryFind rest with
    | Some name -> name
    | None ->
        let spaced =
            System.Text.RegularExpressions.Regex.Replace(rest, "([a-z])([A-Z0-9])", "$1 $2")

        if spaced = "" then
            mode
        else
            string(System.Char.ToUpper spaced.[0]) + spaced.Substring 1

/// All the TV's inputs in the user's order: the ordered ones first, then the rest in the TV's order.
let arranged (order: string[] option) (tv: Tv) =
    let order = order |> Option.defaultValue [||]

    let ordered =
        order
        |> Array.choose(fun id -> tv.Inputs |> Array.tryFind(fun i -> i.Id = id))

    Array.append ordered (tv.Inputs |> Array.filter(fun i -> not(Array.contains i.Id order)))

/// The inputs the Inputs pane steps through, in the user's order without the hidden ones:
/// the connected ones (all of them if none is), so a press cannot land on an unplugged input.
let switchable (order: string[] option) (hidden: string[] option) (tv: Tv) =
    let hidden = hidden |> Option.defaultValue [||]

    let shown =
        arranged order tv
        |> Array.filter(fun i -> not(Array.contains i.Id hidden))

    let connected = shown |> Array.filter(fun i -> i.Connected)
    if connected.Length > 0 then connected else shown

/// The user's name for an input, else the TV's.
let nameOf (names: Domain.PlugRef[] option) (input: TvInput) =
    names
    |> Option.bind(Array.tryFind(fun n -> n.Id = input.Id && n.Name.Trim() <> ""))
    |> Option.map(fun n -> n.Name)
    |> Option.defaultValue input.Label

/// The dial's pages, in tap order. Brightness only with a brightness accessory picked.
let pages (hasBrightness: bool) (hasVolume: bool) = [|
    "status"
    "inputs"
    if hasBrightness then
        "brightness"
    if hasVolume then
        "volume"
    "info"
|]

/// The TV's eARC port (HDMI 2 on LG's 2020-2024 OLEDs). Sound sent over eARC is named after
/// what is on it.
let earcPort = "HDMI_2"

/// "HDMI_1" -> "HDMI 1".
let portName(id: string) =
    id.Replace("_", " ")

let private soundOutputName(output: string) =
    match output with
    | "tv_speaker" -> "TV speakers"
    | "external_arc" -> "eARC device"
    | "external_optical" -> "Optical"
    | "tv_external_speaker" -> "TV + optical"
    | "tv_speaker_headphone" -> "TV + headphones"
    | "headphone" -> "Headphones"
    | "bt_soundbar" -> "Bluetooth"
    | "lineout" -> "Line out"
    | other -> other

/// In use only when the sound goes out over (e)ARC: eArcSupport is just the menu setting,
/// on even with nothing connected.
let private earcState(tv: Tv) =
    match tv.SoundOutput, tv.EArc with
    | Some out, Some "on" when out.StartsWith "external_arc" -> "earc"
    | Some out, _ when out.StartsWith "external_arc" -> "arc"
    | Some _, _ -> "none"
    | None, _ -> ""

/// Where the sound goes. Over eARC: the name of the eARC port's input (the receiver or soundbar).
let private soundName (names: Domain.PlugRef[] option) (tv: Tv) =
    match tv.SoundOutput with
    | Some out when out.StartsWith "external_arc" ->
        tv.Inputs
        |> Array.tryFind(fun i -> i.Id = earcPort)
        |> Option.map(nameOf names)
        |> Option.defaultValue(soundOutputName out)
    | Some out -> soundOutputName out
    | None -> ""

/// The sound is on the TV's own speakers: the volume is the TV's, not the picked fan's.
let onTvSpeakers(tv: Tv) =
    match tv.SoundOutput with
    | Some out -> out.StartsWith "tv_speaker"
    | None -> false

/// The eARC chip state and where the sound goes, as the Volume screen shows them.
let soundOf (names: Domain.PlugRef[] option) (tv: Tv) =
    earcState tv, soundName names tv

/// "48%", or "Muted" (the canvas draws the speaker crossed out for it).
let volumeText (muted: bool) (volume: float option) =
    if muted then
        "Muted"
    else
        volume
        |> Option.map(fun v -> string(int(System.Math.Round v)) + "%")
        |> Option.defaultValue ""

/// The Volume screen alone, for Now Playing's flash on a turn.
let volumeScreen (title: string) (volume: float option) (muted: bool) (earc: string) (sound: string) : obj =
    box {|
        title = title
        on = true
        page = "volume"
        message = if volume.IsNone && not muted then "No volume" else ""
        level = volume |> Option.defaultValue 0.0
        text = volumeText muted volume
        mode = ""
        earc = earc
        sound = sound
    |}

/// The drawing model for TvStatusCanvas.js.
/// page: 0 status, 1 inputs. cursor: the input picked with press-and-turn (index into
/// switchable), which shows the inputs pane. pending: an input just switched to, shown
/// as current until the TV confirms it.
let model
    (title: string)
    (names: Domain.PlugRef[] option)
    (order: string[] option)
    (hidden: string[] option)
    (fetched: Result<Tv[], string> option)
    (tvId: string option)
    (page: string)
    (cursor: int option)
    (pending: string option)
    (brightness: float option)
    (volume: float option)
    (helperUrl: string)
    (atvInput: string option)
    : obj =
    let message text =
        box {|
            title = title
            on = false
            message = text
            input = ""
            chips = [||]
        |}

    match fetched with
    | None -> message "Loading…"
    | Some(Error e) -> message e
    | Some(Ok tvs) ->
        match pick tvs tvId with
        | None ->
            message(
                if tvs.Length = 0 then
                    "No LG TV in the helper"
                else
                    "TV not found"
            )
        | Some tv ->
            let title = if title = "" then tv.Name else title

            // An input just switched to counts as current until the TV says otherwise.
            let tv =
                match pending with
                | Some id ->
                    match tv.Inputs |> Array.tryFind(fun i -> i.Id = id) with
                    | Some input -> {
                        tv with
                            Input = Some input.Id
                            InputLabel = Some input.Label
                            IsApp = false
                      }
                    | None -> tv
                | None -> tv

            if tv.Pairing then
                box {|
                    title = title
                    on = false
                    message = "Accept the prompt on the TV"
                    input = ""
                    chips = [||]
                |}
            elif not tv.Connected || not tv.On then
                box {|
                    title = title
                    on = false
                    message = ""
                    power = "OFF"
                    input = ""
                    chips = [||]
                |}
            elif page = "brightness" && cursor.IsNone then
                let level = brightness |> Option.orElse tv.Backlight

                box {|
                    title = title
                    on = true
                    page = "brightness"
                    message = if level.IsNone then "No brightness" else ""
                    level = level |> Option.defaultValue 0.0
                    text =
                        level
                        |> Option.map(fun b -> string(int(System.Math.Round b)) + "%")
                        |> Option.defaultValue ""
                    mode = tv.PictureMode |> Option.map pictureModeName |> Option.defaultValue ""
                |}
            elif page = "volume" && cursor.IsNone then
                box {|
                    title = title
                    on = true
                    page = "volume"
                    message = if volume.IsNone && not tv.Muted then "No volume" else ""
                    level = volume |> Option.defaultValue 0.0
                    text = volumeText tv.Muted volume
                    mode = ""
                    // Where the sound goes, as on the Input page.
                    earc = earcState tv
                    sound = soundName names tv
                |}
            elif page = "info" && cursor.IsNone then
                let port, name =
                    match tv.Input with
                    | Some id when not tv.IsApp ->
                        let input = tv.Inputs |> Array.tryFind(fun i -> i.Id = id)

                        portName id,
                        (match input with
                         | Some input -> nameOf names input
                         | None -> inputName names tv)
                    | _ -> "App", inputName names tv

                box {|
                    title = title
                    on = true
                    page = "info"
                    message = ""
                    port = port
                    name = name
                    earc = earcState tv
                    sound = soundName names tv
                |}
            elif page = "inputs" || cursor.IsSome then
                let inputs = switchable order hidden tv

                let items =
                    inputs
                    |> Array.mapi(fun i input -> {|
                        name = nameOf names input
                        active = tv.Input = Some input.Id
                        cursor = cursor = Some i
                    |})

                let focus =
                    cursor
                    |> Option.orElse(inputs |> Array.tryFindIndex(fun i -> tv.Input = Some i.Id))

                box {|
                    title = title
                    on = true
                    page = "inputs"
                    message = if inputs.Length = 0 then "No inputs" else ""
                    browsing = cursor.IsSome
                    headline =
                        match focus with
                        | Some i -> items[i].name
                        | None -> inputName names tv
                    focus = focus |> Option.defaultValue 0
                    items = items
                |}
            else
                let chip (text: string) (kind: string) =
                    box {| text = text; kind = kind |}

                let chips = [|
                    if tv.ScreenOff then
                        chip "SCREEN OFF" "off"
                    match tv.DynamicRange with
                    | Some "Dolby Vision" -> chip "DOLBY VISION" "dv"
                    | Some "HDR" -> chip "HDR" "hdr"
                    | Some "HLG" -> chip "HLG" "hdr"
                    | Some "SDR" -> chip "SDR" "sdr"
                    | _ -> ()
                    if tv.GameOptimizer = Some true then
                        chip "GAME" "game"
                    match tv.ToneMapping with
                    | Some "HGIG" -> chip "HGIG" "hgig"
                    | Some "on" when tv.DynamicRange <> Some "SDR" -> chip "DTM" "tm"
                    | _ -> ()
                |]

                // The Apple TV's input: its current app instead of the input's name.
                let atvOnInput =
                    match atvInput with
                    | Some "none" -> None
                    | Some id -> Some id
                    | None ->
                        tv.Inputs
                        |> Array.tryFind(fun i ->
                            (nameOf names i).ToLower().Contains "apple tv"
                            || i.Label.ToLower().Contains "apple tv")
                        |> Option.map(fun i -> i.Id)

                let atvApp =
                    match tv.AtvApp with
                    | Some app when
                        tv.Input.IsSome
                        && tv.Input = atvOnInput
                        && tv.AtvOn <> Some false
                        && app.Trim() <> ""
                        ->
                        Some app
                    | _ -> None

                let icon =
                    match atvApp, tv.AtvAppId with
                    | Some _, Some appId when helperUrl <> "" ->
                        "app:"
                        + helperUrl.TrimEnd('/')
                        + "/appicon?v="
                        + System.Uri.EscapeDataString appId
                    // A TV app (webOS): its icon from the TV, through the helper.
                    | _ when tv.IsApp && tv.Input.IsSome && helperUrl <> "" ->
                        "app:"
                        + helperUrl.TrimEnd('/')
                        + "/tv/appicon?tv="
                        + System.Uri.EscapeDataString tv.Id
                        + "&app="
                        + System.Uri.EscapeDataString tv.Input.Value
                    | _ when
                        not tv.IsApp
                        && tv.Input |> Option.exists(fun i -> i.ToUpper().StartsWith "HDMI")
                        ->
                        "hdmi"
                    | _ -> ""

                box {|
                    title = title
                    on = true
                    page = "status"
                    message = ""
                    power = ""
                    input = atvApp |> Option.defaultValue(inputName names tv)
                    icon = icon
                    isApp = tv.IsApp
                    mode = tv.PictureMode |> Option.map pictureModeName |> Option.defaultValue ""
                    brightness =
                        brightness
                        |> Option.orElse tv.Backlight
                        |> Option.map(fun b -> string(int(System.Math.Round b)) + "%")
                        |> Option.defaultValue ""
                    volume = volumeText tv.Muted volume
                    chips = chips
                |}

/// Asks the helper to switch the TV to an input. Never rejects; resolves to an error text or "".
[<Import("switchTvInput", "./TvStatusCanvas.js")>]
let switchInput(helperUrl: string, tvId: string, inputId: string) : JS.Promise<string> = jsNative

/// Asks the helper to set the TV's own volume. Never rejects; resolves to an error text or "".
[<Import("setTvVolume", "./TvStatusCanvas.js")>]
let setVolume(helperUrl: string, tvId: string, level: int) : JS.Promise<string> = jsNative

/// The plugin's redraw, for when an Apple TV app icon has loaded.
[<Import("onIconLoaded", "./TvStatusCanvas.js")>]
let onIconLoaded(redraw: unit -> unit) : unit = jsNative

/// Changes whenever the image for this model would change.
[<Import("signature", "./TvStatusCanvas.js")>]
let signature(model: obj) : string = jsNative

/// 200 x 100 PNG data URL for the Stream Deck+ dial strip.
[<Import("renderDial", "./TvStatusCanvas.js")>]
let renderDial(model: obj) : string = jsNative

/// 144 x 144 PNG data URL for a key.
[<Import("renderKey", "./TvStatusCanvas.js")>]
let renderKey(model: obj) : string = jsNative
