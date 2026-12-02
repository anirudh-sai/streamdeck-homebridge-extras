module StreamDeck.Homebridge.PiActionNowPlaying

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge.PiModel

let private hint(text: string) =
    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.style [ style.color "#9e9e9e"; style.fontSize 11 ]
                prop.text text
            ]
        ]
    ]

let private commands = [
    "play_pause", "Play / Pause"
    "skip_backward", "Skip back"
    "skip_forward", "Skip forward"
    "previous", "Previous track"
    "next", "Next track"
    "none", "Nothing"
]

let private displays = [
    "artwork", "Artwork"
    "tl", "Artwork, top-left of 2×2"
    "tr", "Artwork, top-right of 2×2"
    "bl", "Artwork, bottom-left of 2×2"
    "br", "Artwork, bottom-right of 2×2"
    "button", "Button icon"
]

let private optionsOf(items: (string * string) list) = [
    for value, text in items do
        Html.option [ prop.value value; prop.text text ]
]

let private keySettings (model: PiModel) (dispatch: PiMsg -> unit) = [
    let setting = model.ActionSetting
    let command = setting.KeyCommand |> Option.defaultValue "play_pause"
    let display = setting.KeyDisplay |> Option.defaultValue "artwork"

    let change command display seconds =
        let orNone fallback value =
            if value = fallback then None else Some value

        dispatch
        <| PiMsg.ChangeNowPlayingKey(orNone "play_pause" command, orNone "artwork" display, seconds)

    Pi.select "Key press" [
        prop.value command
        prop.children(optionsOf commands)
        prop.onChange(fun (value: string) ->
            // A new press also picks its matching look: a skip key shows its button.
            let display' =
                if value <> "play_pause" && value <> "none" && display = "artwork" then
                    "button"
                else
                    display

            change value display' setting.SkipSeconds)
    ]

    Pi.select "Key shows" [
        prop.value display
        prop.children(optionsOf displays)
        prop.onChange(fun (value: string) -> change command value setting.SkipSeconds)
    ]

    if command = "skip_forward" || command = "skip_backward" then
        Pi.input "Seconds" [
            prop.type' "number"
            prop.min 1
            prop.max 600
            prop.placeholder "10"
            prop.value(setting.SkipSeconds |> Option.map string |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let seconds =
                    match System.Int32.TryParse value with
                    | true, n when n >= 1 && n <= 600 && n <> 10 -> Some n
                    | _ -> None

                change command display seconds)
        ]

    hint
        "For a cover across four keys, add four Now Playing keys in a square and set them to top-left, top-right, bottom-left and bottom-right. Each key can do any press."
]

/// Helper URL plus its login (the helper's --username / --password). Stored once in the
/// plugin's shared settings, like the Homebridge login: every Now Playing and Energy action
/// uses them. Shared with Energy.
let helperFields (model: PiModel) (dispatch: PiMsg -> unit) = [
    let shared = model.ServerInfo

    let orNone(value: string) =
        if value = "" then None else Some value

    Pi.input "Helper URL" [
        prop.placeholder "http://homebridge-mac.local:8765"
        prop.disabled(not model.GlobalsLoaded)
        prop.value(shared.HelperUrl |> Option.defaultValue "")
        prop.onChange(fun (value: string) -> dispatch <| PiMsg.ChangeHelperUrl(orNone(value.Trim())))
    ]

    Pi.input "Helper user" [
        prop.placeholder "none"
        prop.disabled(not model.GlobalsLoaded)
        prop.value(shared.HelperUser |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            dispatch
            <| PiMsg.ChangeHelperLogin(orNone(value.Trim()), shared.HelperPassword))
    ]

    Pi.input "Helper password" [
        prop.type' "password"
        prop.disabled(not model.GlobalsLoaded)
        prop.value(shared.HelperPassword |> Option.defaultValue "")
        prop.onChange(fun (value: string) -> dispatch <| PiMsg.ChangeHelperLogin(shared.HelperUser, orNone value))
    ]

    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.style [ style.color "#9e9e9e"; style.fontSize 11 ]
                prop.text
                    "Helper settings are shared: set them once and every Now Playing and Energy Meter action uses them."
            ]
        ]
    ]
]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    yield! helperFields model dispatch

    if model.IsEncoder then
        hint
            "The Now Playing helper on the Homebridge Mac (tools/nowplaying-helper). Dial: press for play/pause, turn for volume."
    else
        yield! keySettings model dispatch
]
