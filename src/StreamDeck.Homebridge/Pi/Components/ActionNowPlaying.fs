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

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    Pi.input "Helper URL" [
        prop.placeholder "http://homebridge-mac.local:8765"
        prop.value(model.ActionSetting.HelperUrl |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            let url = if value.Trim() = "" then None else Some(value.Trim())
            dispatch <| PiMsg.ChangeHelperUrl url)
    ]

    hint
        "The Now Playing helper on the Homebridge Mac (tools/nowplaying-helper). Dial: press for play/pause, turn for volume. Key: press for play/pause."
]
