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

/// The plug menu, filled from the helper's list.
let private plugPicker (model: PiModel) (dispatch: PiMsg -> unit) =
    let devices =
        match model.PowerDevices with
        | Some(Ok devices) -> devices
        | _ -> [||]

    let selected = model.ActionSetting.PowerDevice |> Option.defaultValue ""

    // A plug picked earlier stays listed (by its saved name) while the helper is not answering.
    let missing =
        if
            selected <> ""
            && not(devices |> Array.exists(fun d -> d.Id = selected))
        then
            Some(model.ActionSetting.PowerDeviceName |> Option.defaultValue selected)
        else
            None

    Pi.select "Plug" [
        prop.value selected
        prop.children [
            Html.option [ prop.value ""; prop.text "Pick a plug" ]
            match missing with
            | Some name ->
                // Only "not found" once the helper has answered without it.
                let note =
                    match model.PowerDevices with
                    | Some(Ok _) -> " (not found now)"
                    | Some(Error _) -> " (helper not answering)"
                    | None -> ""

                Html.option [ prop.value selected; prop.text(name + note) ]
            | None -> ()
            for device in devices do
                Html.option [ prop.value device.Id; prop.text $"{device.Name} ({device.Kind})" ]
        ]
        prop.onChange(fun (value: string) ->
            dispatch
            <| PiMsg.SelectPowerDevice(devices |> Array.tryFind(fun d -> d.Id = value)))
    ]

/// "Find plugs again", and what went wrong with the helper's list.
let private findPlugs (model: PiModel) (dispatch: PiMsg -> unit) = [
    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel ]
            Html.button [
                prop.className SdPi.ItemValue
                prop.disabled model.PowerDevicesLoading
                prop.text(
                    if model.PowerDevicesLoading then
                        "Looking for plugs…"
                    else
                        "Find plugs again"
                )
                prop.onClick(fun _ -> dispatch <| PiMsg.LoadPowerDevices true)
            ]
        ]
    ]

    match model.PowerDevices with
    | Some(Error error) -> Pi.message "caution" "orange" error
    | Some(Ok [||]) ->
        Pi.message "caution" "orange" "The helper found no plugs that measure power. Check its log on the Mac."
    | _ -> ()
]

/// Energy Total: one checkbox per plug the helper can read; ticked ones are added up.
let private plugChecklist (model: PiModel) (dispatch: PiMsg -> unit) =
    let devices =
        match model.PowerDevices with
        | Some(Ok devices) -> devices
        | _ -> [||]

    let listed = model.ActionSetting.PowerDeviceList |> Option.defaultValue [||]

    // Plugs in the list the helper does not offer now stay shown (and can be unticked).
    let missing =
        listed
        |> Array.filter(fun p -> not(devices |> Array.exists(fun d -> d.Id = p.Id)))
        |> Array.map(fun p -> {
            Energy.PowerDevice.Id = p.Id
            Energy.PowerDevice.Name = p.Name
            Energy.PowerDevice.Kind =
                if model.PowerDevices.IsNone then
                    "loading"
                else
                    "not found now"
        })

    Html.div [
        prop.className SdPi.Item
        prop.type' "checkbox"
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel; prop.text "Plugs" ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.children [
                    for device in Array.append devices missing do
                        let id = $"plug-{device.Id}"

                        Html.span [
                            prop.className "sdpi-item-child"
                            prop.children [
                                Html.input [
                                    prop.id id
                                    prop.type' "checkbox"
                                    prop.isChecked(listed |> Array.exists(fun p -> p.Id = device.Id))
                                    prop.onChange(fun (_: bool) -> dispatch <| PiMsg.TogglePowerDeviceInList device)
                                ]
                                Html.label [
                                    prop.htmlFor id
                                    prop.children [ Html.span []; Html.text $"{device.Name} ({device.Kind})" ]
                                ]
                            ]
                        ]
                ]
            ]
        ]
    ]

let private labelField (model: PiModel) (dispatch: PiMsg -> unit) (placeholder: string) =
    Pi.input "Label" [
        prop.placeholder placeholder
        prop.value(model.ActionSetting.Label |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            let label = if value.Trim() = "" then None else Some value
            dispatch <| PiMsg.ChangeLabel label)
    ]

/// Energy Total: the list of plugs, added up.
let totalView (model: PiModel) (dispatch: PiMsg -> unit) = [
    yield! PiActionNowPlaying.helperFields model dispatch

    plugChecklist model dispatch

    yield! findPlugs model dispatch

    labelField model dispatch "Total"

    readingChecklist model dispatch

    hint
        "Adds up the ticked plugs: power, current and energy are totals, voltage is the average. A total marked ≈ covers only the plugs that report it, or was calculated (P = V × I). The strip shows how many plugs answered; OFF means every plug is off."
]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    yield! PiActionNowPlaying.helperFields model dispatch

    plugPicker model dispatch

    yield! findPlugs model dispatch

    if model.ActionSetting.PowerDevice.IsSome then
        Pi.input "Label" [
            prop.placeholder(model.ActionSetting.PowerDeviceName |> Option.defaultValue "")
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let label = if value.Trim() = "" then None else Some value
                dispatch <| PiMsg.ChangeLabel label)
        ]

        readingChecklist model dispatch

        Pi.input "Smart Panel" [
            prop.type' "number"
            prop.placeholder "never"
            prop.title "Shown on a Smart Panel key while it draws more than this many watts"
            prop.value(
                model.ActionSetting.SmartAbove
                |> Option.map string
                |> Option.defaultValue ""
            )
            prop.onChange(fun (value: string) ->
                let watts =
                    match System.Double.TryParse value with
                    | true, w when w >= 0.0 -> Some w
                    | _ -> None

                dispatch <| PiMsg.ChangeSmartAbove watts)
        ]

        hint
            "Smart Panel: the watts above which this plug shows on a Smart Panel key (e.g. 10 for \"while it is on\", 200 for heavy use). Blank: never. One key shows the busiest plug above its mark."

    hint
        "The helper on the Homebridge Mac (tools/nowplaying-helper) reads the plugs itself: Tapo (incl. Matter models), Tuya and WiZ sockets, and Homebridge accessories with Eve power readings. A reading a plug does not report is calculated from the other two (P = V × I) and marked ≈. Tapo kWh is today's."
]
