module StreamDeck.Homebridge.PiActionAc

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

let private airConditioners(model: PiModel) =
    model.Accessories |> Map.filter(fun _ service -> Climate.isAc service)

/// The key choices this AC supports, as setting value and label.
let private keyChoices(layout: Climate.AcLayout) = [
    "power", "Power (shows temperature and mode)"
    "temp_up", "Temperature up"
    "temp_down", "Temperature down"
    "fan", "Fan speed (cycles)"
    "swing", layout.Profile.SwingLabel
    if layout.JetId.IsSome then
        "jet", layout.Profile.JetLabel
    if layout.LightId.IsSome then
        "light", "Display light"
    for switchId, name in layout.Switches do
        let label = Climate.switchLabel layout name

        $"switch:{switchId}", (if Climate.isModeSwitch name then $"{label} mode" else label)
]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    let acs = airConditioners model

    yield! PiAccessorySelector.view model dispatch acs

    match model.ActionSetting.AccessoryId with
    | Some uniqueId when acs.ContainsKey uniqueId ->
        let services = model.Accessories |> Map.toArray |> Array.map snd

        let layout = Climate.layoutsOf services |> Map.find uniqueId

        Pi.input "Label" [
            prop.placeholder layout.Name
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let label = if value.Trim() = "" then None else Some value
                dispatch <| PiMsg.ChangeLabel label)
        ]

        hint $"Model: {layout.Profile.Description}"

        // Plugs and switches that could power the AC, leaving out the AC's own switches.
        let ownSwitches =
            set [ yield! layout.Switches |> List.map fst; yield! Option.toList layout.JetId ]

        let candidates =
            services
            |> Array.filter(fun s ->
                (s.``type`` = "Outlet" || s.``type`` = "Switch")
                && not(ownSwitches.Contains s.uniqueId))
            |> Array.sortBy(fun s -> s.serviceName.ToLower(), s.aid)

        // Same-named plugs (e.g. three "AC Main") are numbered so they can be told apart.
        let labelled =
            candidates
            |> Array.map(fun s ->
                let sameName = candidates |> Array.filter(fun o -> o.serviceName = s.serviceName)

                if sameName.Length > 1 then
                    let n = (sameName |> Array.findIndex(fun o -> o.uniqueId = s.uniqueId)) + 1
                    s.uniqueId, $"{s.serviceName} #{n}"
                else
                    s.uniqueId, s.serviceName)

        Pi.select "Main switch" [
            prop.value(model.ActionSetting.MainSwitchId |> Option.defaultValue "")
            prop.children [
                Html.option [ prop.value ""; prop.text "None" ]
                for id, text in labelled do
                    Html.option [ prop.value id; prop.text text ]
            ]
            prop.onChange(fun (value: string) ->
                dispatch
                <| PiMsg.SelectMainSwitch(if value = "" then None else Some value))
        ]

        hint
            "Optional: the smart plug that powers the AC. While it is off, the controls are greyed out. On the dial, press and turn right to turn it on and then the AC; on a key, a press turns the plug on."

        if model.IsEncoder then
            hint
                "Dial: turn for temperature, press and turn for fan speed. Power never changes on a plain press or tap. To turn on, press and turn right while the AC is off (the main switch goes on first). To turn off, take the fan to its lowest speed, press and turn left, then tap the strip to confirm (turn right to cancel). While the AC is on: tap the strip for swing, double tap to step the mode."
        else
            Pi.select "Key" [
                prop.value(model.ActionSetting.AcKey |> Option.defaultValue "power")
                prop.children [
                    for value, text in keyChoices layout do
                        Html.option [ prop.value value; prop.text text ]
                ]
                prop.onChange(fun (value: string) ->
                    dispatch
                    <| PiMsg.SelectAcKey(if value = "power" then None else Some value))
            ]

            hint "Each key does one thing. Set up several keys for a full AC panel."
    | _ -> ()
]
