module StreamDeck.Homebridge.PiActionSensors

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

let private kindName(sensor: Sensors.Sensor) =
    match sensor.Kind with
    | "contact" -> "door"
    | "motion" -> "motion"
    | _ -> "temperature"

/// One checkbox per sensor the helper reads; ticked ones are shown, in the order they were ticked.
let private sensorChecklist (model: PiModel) (dispatch: PiMsg -> unit) =
    let sensors =
        match model.Sensors with
        | Some(Ok sensors) -> sensors
        | _ -> [||]

    let listed = model.ActionSetting.SensorList |> Option.defaultValue [||]

    // Sensors in the list that the helper does not offer now stay shown (and can be unticked).
    let missing =
        listed
        |> Array.filter(fun p -> not(sensors |> Array.exists(fun s -> s.Id = p.Id)))
        |> Array.map(fun p -> {
            Sensors.Sensor.Id = p.Id
            Sensors.Sensor.Name = p.Name
            Sensors.Sensor.Kind = if model.Sensors.IsNone then "loading" else "not found now"
            Sensors.Sensor.Temp = None
            Sensors.Sensor.Unit = "celsius"
            Sensors.Sensor.Humidity = None
            Sensors.Sensor.Open = None
            Sensors.Sensor.Motion = None
            Sensors.Sensor.LastMotion = None
            Sensors.Sensor.Online = true
            Sensors.Sensor.LowBattery = false
            Sensors.Sensor.Hub = ""
        })

    Html.div [
        prop.className SdPi.Item
        prop.type' "checkbox"
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel; prop.text "Sensors" ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.children [
                    for sensor in Array.append sensors missing do
                        let id = $"sensor-{sensor.Id}"

                        let kind =
                            match sensor.Kind with
                            | "climate"
                            | "contact"
                            | "motion" -> kindName sensor
                            | other -> other

                        let detail =
                            [
                                kind
                                if sensor.Hub <> "" then
                                    sensor.Hub
                                if not sensor.Online then
                                    "offline"
                            ]
                            |> String.concat ", "

                        Html.span [
                            prop.className "sdpi-item-child"
                            prop.children [
                                Html.input [
                                    prop.id id
                                    prop.type' "checkbox"
                                    prop.isChecked(listed |> Array.exists(fun p -> p.Id = sensor.Id))
                                    prop.onChange(fun (_: bool) -> dispatch <| PiMsg.ToggleSensorInList sensor)
                                ]
                                Html.label [
                                    prop.htmlFor id
                                    prop.children [ Html.span []; Html.text $"{sensor.Name} ({detail})" ]
                                ]
                            ]
                        ]
                ]
            ]
        ]
    ]

/// A name box for each ticked sensor, empty to keep the sensor's own name.
let private renameFields (model: PiModel) (dispatch: PiMsg -> unit) =
    let listed = model.ActionSetting.SensorList |> Option.defaultValue [||]
    let names = model.ActionSetting.SensorNames |> Option.defaultValue [||]

    [
        for sensor in listed do
            let current =
                names
                |> Array.tryFind(fun n -> n.Id = sensor.Id)
                |> Option.map(fun n -> n.Name)
                |> Option.defaultValue ""

            let own =
                match model.Sensors with
                | Some(Ok all) ->
                    all
                    |> Array.tryFind(fun s -> s.Id = sensor.Id)
                    |> Option.map(fun s -> s.Name)
                    |> Option.defaultValue sensor.Name
                | _ -> sensor.Name

            Pi.input "Name" [
                prop.key $"rename-{sensor.Id}"
                prop.placeholder own
                prop.value current
                prop.onChange(fun (value: string) -> dispatch <| PiMsg.RenameSensor(sensor.Id, value))
            ]
    ]

let private refreshButton (model: PiModel) (dispatch: PiMsg -> unit) = [
    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel ]
            Html.button [
                prop.className SdPi.ItemValue
                prop.text "Refresh the list"
                prop.onClick(fun _ -> dispatch PiMsg.LoadSensors)
            ]
        ]
    ]

    match model.Sensors with
    | Some(Error error) -> Pi.message "caution" "orange" error
    | Some(Ok [||]) ->
        Pi.message
            "caution"
            "orange"
            "The helper found no Tapo hub sensors. It needs the Tapo account login (as for the energy meters); check its log on the Mac."
    | _ -> ()
]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    yield! PiActionNowPlaying.helperFields model dispatch

    sensorChecklist model dispatch

    yield! renameFields model dispatch

    yield! refreshButton model dispatch

    PiActionNowPlaying.showSelect model dispatch [
        "main", "Sensors panel"
        "motion", "Motion panel"
        "scene", "Scene panel"
        "doors", "Doors panel"
        "supply", "Power supply panel"
    ]

    Pi.input "Label" [
        prop.placeholder "Sensors"
        prop.value(model.ActionSetting.Label |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            let label = if value.Trim() = "" then None else Some value
            dispatch <| PiMsg.ChangeLabel label)
    ]

    hint
        "Temperature and humidity of the ticked sensors (each can be renamed in its Name box); with more than fit, they take turns every few seconds. When a ticked door sensor is open, the open doors are shown instead. Read through the helper: Tapo hub sensors (T310 / T315 temperature and humidity, T110 door sensors) and Tuya door sensors (through the Tuya cloud, every 90 s). An offline sensor shows its last state. A press or tap reads the hub again."

    hint
        "A press or tap also steps through the panels: sensors, motion, then the scene (once a Scene Status action has been set up; it uses the same setup). On the scene panel after a failure, a dial press, or a key press, retries the scene. When something happens (motion, a door opening, the scene changing or failing), that panel shows for 30 s, then the picked one again."
]
