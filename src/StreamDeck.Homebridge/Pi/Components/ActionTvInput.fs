module StreamDeck.Homebridge.PiActionTvInput

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge
open StreamDeck.Homebridge.PiModel

let private televisions(model: PiModel) =
    model.Accessories
    |> Map.filter(fun _ service -> TvInputs.isTelevision service)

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

/// One checkbox per input, in the sdpi.css markup (the label draws the box).
let private inputChecklist (model: PiModel) (dispatch: PiMsg -> unit) (inputs: TvInputs.TvInput list) =
    let isIncluded(input: TvInputs.TvInput) =
        match model.ActionSetting.InputIds with
        | Some ids -> Array.contains input.Identifier ids
        | None -> true

    Html.div [
        prop.className SdPi.Item
        prop.type' "checkbox"
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel; prop.text "Inputs" ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.children [
                    for input in inputs do
                        let id = $"tvinput-{input.Identifier}"

                        Html.span [
                            prop.className "sdpi-item-child"
                            prop.children [
                                Html.input [
                                    prop.id id
                                    prop.type' "checkbox"
                                    prop.isChecked(isIncluded input)
                                    prop.onChange(fun (_: bool) -> dispatch <| PiMsg.ToggleTvInput input.Identifier)
                                ]
                                Html.label [ prop.htmlFor id; prop.children [ Html.span []; Html.text input.Name ] ]
                            ]
                        ]
                ]
            ]
        ]
    ]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    let tvs = televisions model

    yield! PiAccessorySelector.view model dispatch tvs

    match model.ActionSetting.AccessoryId with
    | Some uniqueId when tvs.ContainsKey uniqueId ->
        let tv = tvs |> Map.find uniqueId
        let inputs = TvInputs.inputsOf tv (model.Accessories |> Map.toSeq |> Seq.map snd)

        Pi.input "Label" [
            prop.placeholder tv.serviceName
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let label = if value.Trim() = "" then None else Some value
                dispatch <| PiMsg.ChangeLabel label)
        ]

        if inputs.IsEmpty then
            Pi.message
                "caution"
                "orange"
                "No inputs found. Inputs hidden in the Home app's input list are left out; show them there, then refresh."
        else
            inputChecklist model dispatch inputs

            Pi.select "Key press" [
                prop.value(
                    model.ActionSetting.InputId
                    |> Option.map string
                    |> Option.defaultValue "NEXT"
                )
                prop.children [
                    Html.option [ prop.value "NEXT"; prop.text "Next input" ]
                    for input in inputs do
                        Html.option [ prop.value(string input.Identifier); prop.text $"Switch to {input.Name}" ]
                ]
                prop.onChange(fun (value: string) ->
                    let inputId = if value = "NEXT" then None else Some(int value)
                    dispatch <| PiMsg.SelectKeyInput inputId)
            ]

            hint
                "Dial: turn to pick an input, press to switch, or tap an input on the strip. Key: switches to the chosen input, or to the next one. If the TV is off, it turns on first."
    | _ -> ()
]
