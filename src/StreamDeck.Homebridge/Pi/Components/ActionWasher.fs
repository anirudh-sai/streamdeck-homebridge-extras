module StreamDeck.Homebridge.PiActionWasher

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge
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
    Pi.input "Label" [
        prop.placeholder "Washer"
        prop.value(model.ActionSetting.Label |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            let label = if value.Trim() = "" then None else Some value
            dispatch <| PiMsg.ChangeLabel label)
    ]

    Pi.input "Status URL" [
        prop.placeholder(
            match Washer.statusUrl model.ServerInfo.Host None with
            | "" -> "http://homebridge:8582/status"
            | url -> url
        )
        prop.value(model.ActionSetting.WasherUrl |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            let url = if value.Trim() = "" then None else Some(value.Trim())
            dispatch <| PiMsg.ChangeWasherUrl url)
    ]

    hint
        "Reads homebridge-samsung-washer-local (0.3.0 or later): its status on port 8582 of the Homebridge host unless set here. A tap on the strip, or a key press, steps through three pages: the cycle (time left, stage), maintenance (washes until a drum clean, last clean) and energy (this month's kWh and bill, lifetime energy and water). Once the cycle is done, a dial press, then a second within 5 s, starts Drain/Spin through the washer's Homebridge switch, while Remote Control is on."
]
