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

/// One row per input, in the action's order: a checkbox (shown or not), its name (blank:
/// the TV's name) and buttons to move it up or down.
let private inputChecklist
    (model: PiModel)
    (dispatch: PiMsg -> unit)
    (tvNames: Map<int, string>)
    (inputs: TvInputs.TvInput list)
    =
    let isIncluded(input: TvInputs.TvInput) =
        match model.ActionSetting.InputIds with
        | Some ids -> Array.contains input.Identifier ids
        | None -> true

    let customName identifier =
        model.ActionSetting.InputNames
        |> Option.defaultValue [||]
        |> Array.tryFind(fun n -> n.Id = identifier)
        |> Option.map(fun n -> n.Name)
        |> Option.defaultValue ""

    let last = List.length inputs - 1

    let arrow (text: string) (enabled: bool) (onClick: unit -> unit) =
        Html.button [
            prop.text text
            prop.disabled(not enabled)
            prop.style [ style.width 22; style.padding 0; style.marginLeft 2 ]
            prop.onClick(fun _ -> onClick())
        ]

    Html.div [
        prop.className SdPi.Item
        prop.type' "checkbox"
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel; prop.text "Inputs" ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.children [
                    for index, input in List.indexed inputs do
                        let id = $"tvinput-{input.Identifier}"

                        Html.span [
                            prop.className "sdpi-item-child"
                            prop.style [ style.display.flex; style.alignItems.center ]
                            prop.children [
                                Html.input [
                                    prop.id id
                                    prop.type' "checkbox"
                                    prop.isChecked(isIncluded input)
                                    prop.onChange(fun (_: bool) -> dispatch <| PiMsg.ToggleTvInput input.Identifier)
                                ]
                                Html.label [ prop.htmlFor id; prop.children [ Html.span [] ] ]
                                Html.input [
                                    prop.type' "text"
                                    prop.style [ style.flexGrow 1; style.minWidth 0 ]
                                    prop.placeholder(
                                        tvNames
                                        |> Map.tryFind input.Identifier
                                        |> Option.defaultValue input.Name
                                    )
                                    prop.value(customName input.Identifier)
                                    prop.onChange(fun (value: string) ->
                                        dispatch <| PiMsg.RenameTvInput(input.Identifier, value))
                                ]
                                arrow "↑" (index > 0) (fun () -> dispatch <| PiMsg.MoveTvInput(input.Identifier, -1))
                                arrow "↓" (index < last) (fun () -> dispatch <| PiMsg.MoveTvInput(input.Identifier, 1))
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
        let tvInputs = TvInputs.inputsOf tv (model.Accessories |> Map.toSeq |> Seq.map snd)

        let tvNames =
            tvInputs
            |> List.map(fun input -> input.Identifier, input.Name)
            |> Map.ofList

        // In the action's order, with its names.
        let inputs =
            TvInputs.arranged model.ActionSetting {
                UniqueId = tv.uniqueId
                Name = tv.serviceName
                IsOn = false
                ActiveIdentifier = None
                Inputs = tvInputs
            }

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
            inputChecklist model dispatch tvNames inputs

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
                "Inputs: tick the ones to show, type a name to rename one (blank: the TV's name), and use ↑ ↓ to set the order. Dial: hold it down and turn to pick an input, let go to switch (turning without pressing does nothing), or tap an input on the strip. Key: switches to the chosen input, or to the next one. If the TV is off, it turns on first."
    | _ -> ()
]
