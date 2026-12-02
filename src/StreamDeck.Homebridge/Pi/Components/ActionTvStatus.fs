module StreamDeck.Homebridge.PiActionTvStatus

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

let private tvs(model: PiModel) =
    match model.TvStatuses with
    | Some(Ok tvs) -> tvs
    | _ -> [||]

/// The TV menu: only shown when the helper reads more than one TV.
let private tvPicker (model: PiModel) (dispatch: PiMsg -> unit) =
    let all = tvs model

    if all.Length > 1 then
        Html.div [
            prop.className SdPi.Item
            prop.children [
                Html.div [ prop.className SdPi.ItemLabel; prop.text "TV" ]
                Html.select [
                    prop.className SdPi.ItemValue
                    prop.value(model.ActionSetting.StatusTv |> Option.defaultValue "")
                    prop.children [
                        Html.option [ prop.value ""; prop.text "First TV" ]
                        for tv in all do
                            Html.option [ prop.value tv.Id; prop.text tv.Name ]
                    ]
                    prop.onChange(fun (value: string) ->
                        dispatch
                        <| PiMsg.SelectStatusTv(if value = "" then None else Some value))
                ]
            ]
        ]
    else
        Html.none

/// One name box per input of the TV (placeholder: the TV's own name for it).
let private inputNames (model: PiModel) (dispatch: PiMsg -> unit) =
    match TvStatus.pick (tvs model) model.ActionSetting.StatusTv with
    | Some tv when tv.Inputs.Length > 0 ->
        let names = model.ActionSetting.StatusInputNames |> Option.defaultValue [||]

        [
            for input in tv.Inputs do
                Pi.input (input.Id.Replace("_", " ")) [
                    prop.placeholder input.Label
                    prop.value(
                        names
                        |> Array.tryFind(fun n -> n.Id = input.Id)
                        |> Option.map(fun n -> n.Name)
                        |> Option.defaultValue ""
                    )
                    prop.onChange(fun (value: string) -> dispatch <| PiMsg.RenameStatusInput(input.Id, value))
                ]
        ]
    | Some _ -> [
        hint "The TV's input names appear here once the helper is connected to it (the TV must be on)."
      ]
    | None -> []

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    yield! PiActionNowPlaying.helperFields model dispatch

    tvPicker model dispatch

    match model.TvStatuses with
    | Some(Error error) -> Pi.message "caution" "orange" error
    | Some(Ok [||]) ->
        Pi.message
            "caution"
            "orange"
            "The helper reads no LG TV. It uses the TVs of Homebridge's webOS TV plugin; update the helper if it is older than 1.17."
    | Some(Ok _) ->
        match TvStatus.pick (tvs model) model.ActionSetting.StatusTv with
        | Some tv when tv.Pairing ->
            Pi.message "caution" "orange" "Accept the 'Stream Deck helper' prompt on the TV with the remote."
        | _ -> ()
    | None -> ()

    Pi.input "Label" [
        prop.placeholder "TV name"
        prop.value(model.ActionSetting.Label |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            let label = if value.Trim() = "" then None else Some value
            dispatch <| PiMsg.ChangeLabel label)
    ]

    yield! inputNames model dispatch

    if model.IsEncoder then
        // Any Homebridge accessory with a brightness (the webOS TV plugin's backlight bulb).
        let bulbs =
            model.Accessories
            |> Map.toArray
            |> Array.map snd
            |> Array.filter(fun s ->
                s.serviceCharacteristics
                |> Array.exists(fun c -> c.``type`` = "Brightness"))
            |> Array.sortBy(fun s -> s.serviceName.ToLower())

        Pi.select "Brightness from" [
            prop.value(model.ActionSetting.AccessoryId |> Option.defaultValue "")
            prop.children [
                Html.option [ prop.value ""; prop.text "None (no Brightness page)" ]
                for s in bulbs do
                    Html.option [ prop.value s.uniqueId; prop.text s.serviceName ]
            ]
            prop.onChange(fun (value: string) ->
                dispatch
                <| PiMsg.SelectAccessory(if value = "" then None else Some value))
        ]

    hint
        "Dial: tap to step through the pages. Status: power, input (renamed above), picture mode, brightness, SDR / HDR / DOLBY VISION, GAME (Game Optimizer, which ALLM switches to), HGIG or DTM, SCREEN OFF. Inputs: press and turn to pick, release to switch (in a Dial Stack, 1.5 s after the dial stops). Brightness (with a bulb picked above): turn to adjust. Input: the HDMI port, its name, eARC and where the sound goes. The helper on the Homebridge Mac keeps a connection to the TV; the first time, accept its prompt on the TV. Frame rate, QMS, VRR, ALLM and the signal format cannot be read over the TV's network API."
]
