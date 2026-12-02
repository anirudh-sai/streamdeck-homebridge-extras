module StreamDeck.Homebridge.PiActionEnergy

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

/// One checkbox per reading, in the sdpi.css markup (the label draws the box).
let private readingChecklist (model: PiModel) (dispatch: PiMsg -> unit) =
    let chosen =
        model.ActionSetting.EnergyReadings
        |> Option.defaultValue Energy.readingKeys

    Html.div [
        prop.className SdPi.Item
        prop.type' "checkbox"
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel; prop.text "Show" ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.children [
                    for key in Energy.readingKeys do
                        let id = $"energy-{key}"

                        Html.span [
                            prop.className "sdpi-item-child"
                            prop.children [
                                Html.input [
                                    prop.id id
                                    prop.type' "checkbox"
                                    prop.isChecked(Array.contains key chosen)
                                    prop.onChange(fun (_: bool) -> dispatch <| PiMsg.ToggleEnergyReading key)
                                ]
                                Html.label [
                                    prop.htmlFor id
                                    prop.children [ Html.span []; Html.text(Energy.readingName key) ]
                                ]
                            ]
                        ]
                ]
            ]
        ]
    ]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    // Power readings sit on the plug's accessory, so any plug or switch can be picked.
    let plugs =
        model.Accessories
        |> Map.filter(fun _ service -> service.``type`` = "Outlet" || service.``type`` = "Switch")

    yield! PiAccessorySelector.view model dispatch plugs

    match model.ActionSetting.AccessoryId with
    | Some uniqueId when plugs.ContainsKey uniqueId ->
        Pi.input "Label" [
            prop.placeholder plugs[uniqueId].serviceName
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let label = if value.Trim() = "" then None else Some value
                dispatch <| PiMsg.ChangeLabel label)
        ]

        Pi.input "Helper URL" [
            prop.placeholder "http://homebridge-mac.local:8765"
            prop.value(model.ActionSetting.HelperUrl |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let url = if value.Trim() = "" then None else Some(value.Trim())
                dispatch <| PiMsg.ChangeHelperUrl url)
        ]

        readingChecklist model dispatch

        hint
            "Readings come through the helper on the Homebridge Mac (tools/nowplaying-helper), because Homebridge UI does not pass power readings on. The plug has to measure power (e.g. Tapo P110, not P100). A reading the plug does not report is calculated from the other two (P = V × I) and marked ≈."
    | _ -> ()
]
