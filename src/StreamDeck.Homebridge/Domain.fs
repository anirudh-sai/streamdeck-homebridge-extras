module StreamDeck.Homebridge.Domain

open Fable.SimpleJson

type GlobalSettings = {
    Host: string
    UserName: string
    Password: string
    UpdateInterval: int
}

type ActionSetting = {
    AccessoryId: string option
    CharacteristicType: string option
    TargetValue: float option
    Speed: int option
    /// Readout only: text shown above the value. Defaults to the accessory name.
    Label: string option
    /// Now Playing only: base URL of the helper on the Homebridge Mac, e.g. http://mac.local:8765
    HelperUrl: string option
    /// TV Input only: identifiers of the inputs to show. None means all of the TV's inputs.
    InputIds: int[] option
    /// TV Input key only: the input the key switches to. None means "next input".
    InputId: int option
    /// Now Playing key only: what a press does. play_pause (default), next, previous,
    /// skip_forward, skip_backward or none.
    KeyCommand: string option
    /// Now Playing key only: artwork (default, whole cover), tl / tr / bl / br (one
    /// quarter of a cover spread over a 2 x 2 block of keys) or button (the press's icon).
    KeyDisplay: string option
    /// Now Playing key only: seconds for skip_forward / skip_backward. Default 10.
    SkipSeconds: int option
}

let emptyActionSetting = {
    AccessoryId = None
    CharacteristicType = None
    TargetValue = None
    Speed = None
    Label = None
    HelperUrl = None
    InputIds = None
    InputId = None
    KeyCommand = None
    KeyDisplay = None
    SkipSeconds = None
}

module ActionName =
    [<Literal>]
    let ConfigUi = "com.sergeytihon.homebridge.config-ui"

    [<Literal>]
    let Switch = "com.sergeytihon.homebridge.switch"

    [<Literal>]
    let Set = "com.sergeytihon.homebridge.set"

    [<Literal>]
    let Adjust = "com.sergeytihon.homebridge.adjust"

    [<Literal>]
    let Readout = "com.sergeytihon.homebridge.readout"

    [<Literal>]
    let NowPlaying = "com.sergeytihon.homebridge.nowplaying"

    /// A Sensor Readout fixed to an air quality sensor: rating, PM2.5 and PM10 on one dial strip.
    [<Literal>]
    let AirQuality = "com.sergeytihon.homebridge.airquality"

    /// Switches a TV between its inputs (HDMI ports, apps): a dial with an input row, or a key.
    [<Literal>]
    let TvInput = "com.sergeytihon.homebridge.tvinput"

    /// Actions drawn by the readout code (they share its polling and rendering).
    let isReadout(action: string) =
        action = Readout || action = AirQuality

let inline tryParse<'t>(setting: obj) : 't option =
    SimpleJson.fromObjectLiteral setting
    |> Option.bind(fun json ->
        match Json.tryConvertFromJsonAs json with
        | Ok x -> Some x
        | Error _ -> None)
