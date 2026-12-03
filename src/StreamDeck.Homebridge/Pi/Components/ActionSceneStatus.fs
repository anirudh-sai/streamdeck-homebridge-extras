module StreamDeck.Homebridge.PiActionSceneStatus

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

let private heading(text: string) =
    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.style [ style.fontWeight 600; style.marginTop 6 ]
                prop.text text
            ]
        ]
    ]

let private optionText(value: string) =
    if value.Trim() = "" then None else Some value

/// Switches in Homebridge, sorted by name; same-named ones are numbered.
let private switches(model: PiModel) =
    let candidates =
        model.Accessories
        |> Map.toArray
        |> Array.map snd
        |> Array.filter(fun s -> s.``type`` = "Switch")
        |> Array.sortBy(fun s -> s.serviceName.ToLower(), s.aid)

    candidates
    |> Array.map(fun s ->
        let sameName = candidates |> Array.filter(fun o -> o.serviceName = s.serviceName)

        if sameName.Length > 1 then
            let n = (sameName |> Array.findIndex(fun o -> o.uniqueId = s.uniqueId)) + 1
            s.uniqueId, $"{s.serviceName} #{n}"
        else
            s.uniqueId, s.serviceName)

/// Locks and switches (Auto On can be either), sorted by name.
let private locksAndSwitches(model: PiModel) =
    let locks =
        model.Accessories
        |> Map.toArray
        |> Array.map snd
        |> Array.filter(fun s -> s.``type`` = "LockMechanism")
        |> Array.sortBy(fun s -> s.serviceName.ToLower(), s.aid)
        |> Array.map(fun s -> s.uniqueId, s.serviceName + " (lock)")

    Array.append locks (switches model)

let private switchSelect
    (all: (string * string)[])
    (label: string)
    (value: string option)
    (onPick: string option -> unit)
    =
    Pi.select label [
        prop.value(value |> Option.defaultValue "")
        prop.children [
            Html.option [ prop.value ""; prop.text "None" ]
            for id, text in all do
                Html.option [ prop.value id; prop.text text ]
        ]
        prop.onChange(fun (value: string) -> onPick(optionText value))
    ]

/// Name and energy saver name of one scene, side by side.
let private nameInputs (placeholder: string) (entry: Domain.SceneEntry) (onChange: Domain.SceneEntry -> unit) =
    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel; prop.text "" ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.style [ style.display.flex; style.gap 4 ]
                prop.children [
                    Html.input [
                        prop.type' "text"
                        prop.style [ style.flexGrow 1; style.minWidth 0 ]
                        prop.placeholder placeholder
                        prop.title "Name"
                        prop.value(entry.Name |> Option.defaultValue "")
                        prop.onChange(fun (value: string) -> onChange { entry with Name = optionText value })
                    ]
                    Html.input [
                        prop.type' "text"
                        prop.style [ style.flexGrow 1; style.minWidth 0 ]
                        prop.placeholder "Energy saver name"
                        prop.title "Name during a power cut (blank: the same name)"
                        prop.value(entry.SaverName |> Option.defaultValue "")
                        prop.onChange(fun (value: string) ->
                            onChange {
                                entry with
                                    SaverName = optionText value
                            })
                    ]
                ]
            ]
        ]
    ]

/// The shared setup; settings from 1.26.0.0 kept it in the action, and move over on the first edit.
let private sharedConfig(model: PiModel) =
    match model.ServerInfo.Scene with
    | Some cfg when cfg.Scenes.Length > 0 -> cfg
    | _ -> SceneStatus.config model.ActionSetting

let private body (showLabel: bool) (model: PiModel) (dispatch: PiMsg -> unit) = [
    let cfg = sharedConfig model

    let all = switches model

    let nameOf id =
        all
        |> Array.tryFind(fun (i, _) -> i = id)
        |> Option.map snd
        |> Option.defaultValue ""

    let change(cfg: Domain.SceneConfig) =
        dispatch <| PiMsg.ChangeScene cfg

    if showLabel then
        Pi.input "Label" [
            prop.placeholder "Scene"
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) -> dispatch <| PiMsg.ChangeLabel(optionText value))
        ]

    hint "The setup below is shared: every Scene Status and Scene Controller action and the Sensors scene panel use it."

    heading "Scenes"

    for index, entry in Array.indexed cfg.Scenes do
        let replace(updated: Domain.SceneEntry) =
            change {
                cfg with
                    Scenes = cfg.Scenes |> Array.mapi(fun i e -> if i = index then updated else e)
            }

        Html.div [
            prop.className SdPi.Item
            prop.children [
                Html.div [ prop.className SdPi.ItemLabel; prop.text $"Scene {index + 1}" ]
                Html.div [
                    prop.className SdPi.ItemValue
                    prop.style [ style.display.flex; style.gap 4 ]
                    prop.children [
                        Html.select [
                            prop.className SdPi.ItemValue
                            prop.style [ style.flexGrow 1; style.minWidth 0 ]
                            prop.value entry.Id
                            prop.children [
                                for id, text in all do
                                    Html.option [ prop.value id; prop.text text ]
                            ]
                            prop.onChange(fun (value: string) -> replace { entry with Id = value })
                        ]
                        let move(by: int) =
                            let target = index + by

                            if target >= 0 && target < cfg.Scenes.Length then
                                let scenes = Array.copy cfg.Scenes
                                scenes[index] <- cfg.Scenes[target]
                                scenes[target] <- cfg.Scenes[index]
                                change { cfg with Scenes = scenes }

                        Html.button [
                            prop.text "↑"
                            prop.title "Move up"
                            prop.disabled((index = 0))
                            prop.style [ style.width 22; style.padding 0 ]
                            prop.onClick(fun _ -> move -1)
                        ]

                        Html.button [
                            prop.text "↓"
                            prop.title "Move down"
                            prop.disabled((index = cfg.Scenes.Length - 1))
                            prop.style [ style.width 22; style.padding 0 ]
                            prop.onClick(fun _ -> move 1)
                        ]

                        Html.button [
                            prop.text "✕"
                            prop.title "Remove this scene"
                            prop.style [ style.width 22; style.padding 0 ]
                            prop.onClick(fun _ ->
                                change {
                                    cfg with
                                        Scenes = cfg.Scenes |> Array.removeAt index
                                })
                        ]
                    ]
                ]
            ]
        ]

        nameInputs (nameOf entry.Id) entry replace

    if all.Length > 0 then
        Pi.button "Add scene" (fun _ ->
            let used = cfg.Scenes |> Array.map(fun s -> s.Id) |> set
            // Start from the first switch not already in the list.
            let id =
                all
                |> Array.tryFind(fun (id, _) -> not(used.Contains id))
                |> Option.defaultValue all[0]
                |> fst

            change {
                cfg with
                    Scenes =
                        Array.append cfg.Scenes [|
                            {
                                Domain.SceneEntry.Id = id
                                Domain.SceneEntry.Name = None
                                Domain.SceneEntry.SaverName = None
                            }
                        |]
            })

    hint
        "One stateful switch per scene: the one that is on names the scene. ↑ ↓ set the order the Scene Controller steps through them. The energy saver name is shown during a power cut; blank keeps the same name."

    heading "Movie Mode"

    switchSelect all "Movie Mode" (cfg.Movie |> Option.map(fun m -> m.Id)) (fun picked ->
        change {
            cfg with
                Movie =
                    picked
                    |> Option.map(fun id ->
                        match cfg.Movie with
                        | Some m -> { m with Id = id }
                        | None -> {
                            Domain.SceneEntry.Id = id
                            Domain.SceneEntry.Name = Some "Movie Mode"
                            Domain.SceneEntry.SaverName = None
                          })
        })

    match cfg.Movie with
    | Some movie -> nameInputs "Movie Mode" movie (fun m -> change { cfg with Movie = Some m })
    | None -> ()

    hint "While it is on, its name replaces the scene's (the scene is shown under it)."

    heading "Scene logic"

    switchSelect all "Scene is set" cfg.SetId (fun id -> change { cfg with SetId = id })
    switchSelect all "Executing" cfg.ExecutingId (fun id -> change { cfg with ExecutingId = id })
    switchSelect all "Trigger" cfg.TriggerId (fun id -> change { cfg with TriggerId = id })

    hint
        "Scene is set: on once the scene is confirmed. Executing: the lock held while a scene is being set; still on after 30 s means it failed. Trigger: the switch that runs the scene logic. After a failure, a tap (or a dial press) turns Executing and Scene is set off, then the trigger on."

    heading "Power and bedroom"

    switchSelect all "Power" cfg.SupplyId (fun id -> change { cfg with SupplyId = id })
    switchSelect all "Bedroom off" cfg.BedroomOffId (fun id -> change { cfg with BedroomOffId = id })

    hint "Power: on with mains power, off during a power cut. Bedroom off: on while the bedroom lights are off."

    heading "Sleep and wake-up"

    switchSelect all "Sleep" cfg.SleepId (fun id -> change { cfg with SleepId = id })
    switchSelect all "Wake-up set" cfg.WakeId (fun id -> change { cfg with WakeId = id })
    switchSelect all "Work from Home" cfg.WfhId (fun id -> change { cfg with WfhId = id })

    hint
        "Sleep: on in sleep mode (a bed shows next to the scene). Wake-up set: on while a wake-up is set (a sunrise shows). Work from Home: on while working from home (a briefcase shows). With no scene on, the state shows instead: Sleep Mode, or Wake-up not set."

    heading "Auto On and time of day"

    switchSelect (locksAndSwitches model) "Auto On" cfg.AutoOnId (fun id -> change { cfg with AutoOnId = id })
    switchSelect all "Day" cfg.DayId (fun id -> change { cfg with DayId = id })
    switchSelect all "Night" cfg.NightId (fun id -> change { cfg with NightId = id })

    hint
        "Auto On: a lock (or switch) that is locked while the home turns lights and plugs back on by itself and its sensor automations run: a green lock shows; unlocked (Auto On disabled): a red open lock. Day / Night: a DAY or NIGHT chip shows."
]

let view (model: PiModel) (dispatch: PiMsg -> unit) =
    body true model dispatch

/// Scene Controller: what this button does, then the shared scene setup.
let controllerView (model: PiModel) (dispatch: PiMsg -> unit) = [
    let cfg = sharedConfig model
    let all = switches model

    let nameOf(entry: Domain.SceneEntry) =
        match entry.Name with
        | Some n when n.Trim() <> "" -> n
        | _ ->
            all
            |> Array.tryFind(fun (i, _) -> i = entry.Id)
            |> Option.map snd
            |> Option.defaultValue entry.Id

    Pi.select "Button" [
        prop.value(model.ActionSetting.Control |> Option.defaultValue "dynamic")
        prop.children [
            Html.option [ prop.value "dynamic"; prop.text "Dynamic: scene status, pick a scene" ]
            for entry in cfg.Scenes do
                Html.option [ prop.value("scene:" + entry.Id); prop.text("Set " + nameOf entry) ]
            if cfg.Movie.IsSome then
                Html.option [ prop.value "movie"; prop.text "Movie Mode on / off" ]
            Html.option [ prop.value "bedroom"; prop.text "Bedroom on / off" ]
            Html.option [ prop.value "reset"; prop.text "Reset (clear the lock)" ]
        ]
        prop.onChange(fun (value: string) ->
            dispatch
            <| PiMsg.ChangeControl(if value = "dynamic" then None else Some value))
    ]

    Pi.input "Label" [
        prop.placeholder "Scene"
        prop.value(model.ActionSetting.Label |> Option.defaultValue "")
        prop.onChange(fun (value: string) -> dispatch <| PiMsg.ChangeLabel(optionText value))
    ]

    hint
        "Dynamic shows the scene status, as Scene Status does. Dial: press and turn to pick the bedroom lights (first) or a scene (once the picker shows, plain turns move it too); it is set 3 s after the last move (the countdown shows). After a failure, a plain press or a tap resets. Key: each press shows the next one (bedroom lights, then the scenes), set 2 s after the last press."

    hint
        "One scene per button: a press turns that scene's switch on. Movie Mode: a press turns it off; turning it on takes a double press or a long press. Bedroom: a press switches the bedroom lights. Reset: a press turns Executing and Scene is set off (no trigger)."

    heading "Scene setup (shared)"

    yield! body false model dispatch
]
