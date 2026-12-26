module StreamDeck.Homebridge.PiActionFreshener

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge.PiModel

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    Pi.input "Label" [
        prop.placeholder "Freshener"
        prop.value(model.ActionSetting.Label |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            let label = if value.Trim() = "" then None else Some value
            dispatch <| PiMsg.ChangeLabel label)
    ]

    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.style [ style.color "#9e9e9e"; style.fontSize 11 ]
                prop.text
                    "Shows when the air freshener last sprayed. A press (key or dial) sprays now, whatever the rules say; the next automatic spray counts from it. The battery level is read after each spray; a line warns when the batteries are low, or when the freshener's own timer is on. Works on the Mac where the freshener's helper app runs. The rules (light, door, humidity, recent shower) are under Bathroom freshener in a Scene Controller's settings."
            ]
        ]
    ]
]
