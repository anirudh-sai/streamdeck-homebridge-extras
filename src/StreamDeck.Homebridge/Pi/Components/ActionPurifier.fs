module StreamDeck.Homebridge.PiActionPurifier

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

/// The key choices this purifier supports, as setting value and label.
let private keyChoices(layout: Purifier.PurifierLayout) = [
    "power", "Power (shows fan speed and PM2.5)"
    "fan", "Fan speed (cycles, then Auto)"
    "fan_up", "Fan speed up"
    "fan_down", "Fan speed down"
    "auto", "Auto mode"
    if layout.NightId.IsSome then
        "night", "Night mode (sleep)"
    if layout.MonitoringId.IsSome then
        "monitoring", "Continuous monitoring"
    "info", "Info (cycles air quality, PM2.5, PM10, filter)"
]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    let purifiers =
        model.Accessories
        |> Map.filter(fun _ service -> Purifier.isPurifier service)

    yield! PiAccessorySelector.view model dispatch purifiers

    match model.ActionSetting.AccessoryId with
    | Some uniqueId when purifiers.ContainsKey uniqueId ->
        let services = model.Accessories |> Map.toArray |> Array.map snd
        let layout = Purifier.layoutsOf services |> Map.find uniqueId

        Pi.input "Label" [
            prop.placeholder layout.Name
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let label = if value.Trim() = "" then None else Some value
                dispatch <| PiMsg.ChangeLabel label)
        ]

        let found = [
            if layout.NightId.IsSome then
                "Night mode"
            if layout.MonitoringId.IsSome then
                "Continuous monitoring"
            if layout.SensorId.IsSome then
                "Air quality sensor"
        ]

        hint(
            if found.IsEmpty then
                "Found: power and fan speed only."
            else
                "Found: power, fan speed, " + String.concat ", " found + "."
        )

        if model.IsEncoder then
            PiActionNowPlaying.showSelect model dispatch [
                "page:0", "Main page"
                "page:1", "Air quality page"
                "page:2", "Filter page"
            ]

            hint
                "Show: Dynamic pages through on a tap and brings up the air page when PM is high; a fixed page stays put."

            hint
                "Dial: turn for fan speed (past the top speed comes Auto). Press for power. Press and turn to pick Night mode or continuous monitoring (each shows whether it is on); release to toggle the picked one. Tap the strip to cycle the info pages (fan, air quality, filter); the page stays until the next tap."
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

            hint "Each key does one thing. Set up several keys for a full purifier panel."
    | _ -> ()
]
