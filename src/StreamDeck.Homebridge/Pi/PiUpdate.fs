module StreamDeck.Homebridge.PiUpdate

open Browser
open Elmish
open StreamDeck.SDK.Dto
open StreamDeck.SDK.PiModel
open StreamDeck.Homebridge
open StreamDeck.Homebridge.PiModel

let filterCharacteristics filter (accessory: Client.AccessoryDetails) = {
    accessory with
        serviceCharacteristics = accessory.serviceCharacteristics |> Array.filter filter
}

let hasValue(ch: Client.AccessoryServiceCharacteristic) =
    match ch.value with
    | Some x when not(isNull x) -> true
    | _ -> false

let filterBoolCharacteristics =
    filterCharacteristics(fun x ->
        x.canWrite
        && hasValue x // we can modify value
        && (x.format = "bool" // it is boolean
            || x.format = "uint8" && x.minValue = Some 0 && x.maxValue = Some 1) // or behave like boolean
    )

let filterRangeCharacteristics =
    filterCharacteristics(fun x ->
        if x.canWrite && hasValue x then
            match x.format, x.minValue, x.maxValue with
            | "uint8", Some a, Some b when b - a > 1 -> true
            | "float", Some a, Some b when b - a > 1 -> true
            | "int", Some a, Some b when b - a > 1 -> true
            | _ -> false
        else
            false)

/// Anything with a current value can be shown on a readout key, writable or not.
let filterReadableCharacteristics = filterCharacteristics hasValue

let getCharacteristic characteristicType (accessory: Client.AccessoryDetails) =
    accessory.serviceCharacteristics
    |> Array.find(fun x -> x.``type`` = characteristicType)

let sdDispatch msg (model: PiModel) =
    match model.ReplyAgent with
    | Some agent -> agent.Post msg
    | None -> console.error("Message send before replyAgent assigned", msg)

/// Energy: asks the helper for its plugs the first time the settings page has what it needs.
let loadPowerDevicesOnce(model: PiModel) =
    if
        (model.ActionType |> Option.exists Domain.ActionName.isEnergy)
        && model.PowerDevices.IsNone
        && not model.PowerDevicesLoading
        && model.GlobalsLoaded
        && Domain.helperBase (Some model.ServerInfo) model.ActionSetting <> ""
    then
        Cmd.ofMsg(PiMsg.LoadPowerDevices false)
    else
        Cmd.none

/// Sensors: asks the helper for its hub sensors the first time the settings page has what it needs.
let loadSensorsOnce(model: PiModel) =
    if
        (model.ActionType = Some Domain.ActionName.Sensors
         // The bathroom freshener's door and humidity pickers.
         || model.ActionType |> Option.exists Domain.ActionName.isScene)
        && model.Sensors.IsNone
        && model.GlobalsLoaded
        && Domain.helperBase (Some model.ServerInfo) model.ActionSetting <> ""
    then
        Cmd.ofMsg PiMsg.LoadSensors
    else
        Cmd.none

/// TV Status and Now Playing dials: ask the helper for its TVs the first time the settings page has what it needs.
let loadTvStatusesOnce(model: PiModel) =
    if
        (model.ActionType = Some Domain.ActionName.TvStatus
         || model.ActionType = Some Domain.ActionName.NowPlaying
            && model.IsEncoder)
        && model.TvStatuses.IsNone
        && model.GlobalsLoaded
        && Domain.helperBase (Some model.ServerInfo) model.ActionSetting <> ""
    then
        Cmd.ofMsg PiMsg.LoadTvStatuses
    else
        Cmd.none

/// Saves the shared helper settings (every action uses them), and drops the action's own
/// helper settings from before 1.15.3 so they cannot come back if the shared URL is cleared.
let saveSharedHelper (model: PiModel) (serverInfo: Domain.GlobalSettings) =
    if not model.GlobalsLoaded then
        model, Cmd.none // not loaded yet: saving now would overwrite the Homebridge login
    else
        let setting = {
            model.ActionSetting with
                HelperUrl = None
                HelperUser = None
                HelperPassword = None
        }

        let model' = {
            model with
                ServerInfo = serverInfo
                ActionSetting = setting
        }

        model |> sdDispatch(PiCommand.SetGlobalSettings serverInfo)

        if setting <> model.ActionSetting then
            model |> sdDispatch(PiCommand.SetSettings setting)

        model', Cmd.none

let update (msg: PiMsg) (model: PiModel) =
    match msg with
    | PiMsg.PiConnected(startArgs, replyAgent) ->
        let model' = {
            model with
                ReplyAgent = Some replyAgent
                ActionType = startArgs.ActionInfo |> Option.map(fun x -> x.action)
                IsEncoder =
                    startArgs.ActionInfo
                    |> Option.exists(fun x -> x.payload.controller = "Encoder")
        }

        let model' =
            startArgs.ActionInfo
            |> Option.map(fun x -> x.payload.settings)
            |> Option.bind Domain.tryParse<Domain.ActionSetting>
            |> function
                | Some x -> { model' with ActionSetting = x }
                | None -> model'

        // Opening the settings page: ask the helper for its plugs (the list it already has, no new search).
        model',
        Cmd.batch [
            loadPowerDevicesOnce model'
            loadTvStatusesOnce model'
            loadSensorsOnce model'
        ]
    | PiMsg.GlobalSettingsReceived settings ->
        // Moving to the shared helper: the first action opened with its own helper settings
        // (from before 1.15.3) hands them to the shared settings.
        let hasUrl(url: string option) =
            (url |> Option.defaultValue "").Trim() <> ""

        let adopt = not(hasUrl settings.HelperUrl) && hasUrl model.ActionSetting.HelperUrl

        let settings =
            if adopt then
                {
                    settings with
                        HelperUrl = model.ActionSetting.HelperUrl
                        HelperUser = model.ActionSetting.HelperUser
                        HelperPassword = model.ActionSetting.HelperPassword
                }
            else
                settings

        let model' = {
            model with
                ServerInfo = settings
                GlobalsLoaded = true
                Client = Error null
        }

        if adopt then
            model' |> sdDispatch(PiCommand.SetGlobalSettings settings)

        model',
        Cmd.batch [
            Cmd.ofMsg(PiMsg.Login false)
            loadPowerDevicesOnce model'
            loadTvStatusesOnce model'
            loadSensorsOnce model'
        ]
    | PiMsg.ActionSettingReceived settings ->
        let model' = { model with ActionSetting = settings }

        model',
        Cmd.batch [
            loadPowerDevicesOnce model'
            loadTvStatusesOnce model'
            loadSensorsOnce model'
        ]
    | PiMsg.UpdateServerInfo serverInfo ->
        let model' = {
            model with
                ServerInfo = serverInfo
                Client = Error null
        }

        model', Cmd.none
    | PiMsg.Login manual ->
        let delayedCmd(dispatch: PiMsg -> unit) : unit =
            async {
                let client = Client.HomebridgeClient model.ServerInfo
                let! result = client.TestAuth()

                match manual, result with
                | true, Ok _ -> model |> sdDispatch(PiCommand.SetGlobalSettings model.ServerInfo)
                | _ -> ()

                result
                |> Result.map(fun () -> client)
                |> PiMsg.SetHomebridgeClient
                |> dispatch

            }
            |> Async.StartImmediate

        { model with IsLoading = Ok true }, Cmd.ofEffect delayedCmd
    | PiMsg.SetHomebridgeClient client ->
        let cmd =
            match client with
            | Ok _ -> Cmd.ofMsg PiMsg.GetData
            | _ -> Cmd.none

        let model' = {
            model with
                Client = client
                IsLoading = Ok false
        }

        model', cmd
    | PiMsg.Logout -> { model with Client = Error null }, Cmd.none
    | PiMsg.GetData ->
        let delayedCmd(dispatch: PiMsg -> unit) : unit =
            async {
                match model.Client with
                | Ok client ->
                    let! layout = client.GetAccessoriesLayout()

                    let layout =
                        match layout with
                        | Ok layout -> layout
                        | Error _ -> [||]

                    match! client.GetAccessories() with
                    | Ok accessories ->
                        let devicesInLayout =
                            layout
                            |> Array.collect(fun room -> room.services |> Array.map(fun x -> x.uniqueId))
                            |> Set.ofArray

                        let missingDevices =
                            accessories
                            |> Array.filter(fun x -> devicesInLayout |> Set.contains x.uniqueId |> not)

                        let layout' =
                            if missingDevices.Length = 0 then
                                layout
                            else
                                Array.append layout [|
                                    {
                                        ``name`` = "Others"
                                        services =
                                            missingDevices
                                            |> Array.map(fun x -> {
                                                uniqueId = x.uniqueId
                                                aid = x.aid
                                                iid = x.iid
                                                uuid = x.uuid
                                                customName = Some x.serviceName
                                            })
                                    }
                                |]

                        dispatch <| PiMsg.SetData(accessories, layout')
                    | Error e -> dispatch <| PiMsg.ResetLoading $"Cannot get list of accessories. {e}"
                | Error e -> dispatch <| PiMsg.ResetLoading $"User is not authenticated. {e}"
            }
            |> Async.StartImmediate

        { model with IsLoading = Ok true }, Cmd.ofEffect delayedCmd
    | PiMsg.SetData(accessories, layout) ->
        let toMap(accessories: Client.AccessoryDetails[]) =
            accessories |> Array.map(fun x -> x.uniqueId, x) |> Map.ofArray

        let state = {
            model with
                Accessories = accessories |> toMap
                SwitchAccessories = accessories |> Array.map filterBoolCharacteristics |> toMap
                RangeAccessories = accessories |> Array.map filterRangeCharacteristics |> toMap
                ReadoutAccessories = accessories |> Array.map filterReadableCharacteristics |> toMap
                Layout = layout
                IsLoading = Ok false
        }

        state, Cmd.none
    | PiMsg.ResetLoading error -> { model with IsLoading = Error error }, Cmd.none
    | PiMsg.SelectActionType actionType ->
        let model' = { model with ActionType = actionType }

        model',
        Cmd.batch [
            loadPowerDevicesOnce model'
            loadTvStatusesOnce model'
            loadSensorsOnce model'
        ]
    | PiMsg.SelectAccessory uniqueId ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        AccessoryId = uniqueId
                        CharacteristicType = None
                        TargetValue = None
                        InputIds = None
                        InputId = None
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.SelectCharacteristic characteristicType ->
        let targetValue =
            match characteristicType, model.ActionSetting.AccessoryId with
            | Some characteristicType, Some accessoryId ->
                let ch =
                    model.Accessories
                    |> Map.find accessoryId
                    |> getCharacteristic characteristicType

                // Readouts can pick string-valued characteristics; only numbers are valid targets.
                match ch.value with
                | Some(:? float as value) -> Some value
                | Some(:? bool as value) -> Some(if value then 1.0 else 0.0)
                | _ -> None
            | _ -> None

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        CharacteristicType = characteristicType
                        TargetValue = targetValue
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeTargetValue targetValue ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        TargetValue = targetValue
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeSpeed speed ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        Speed = speed
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeLabel label ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        Label = label
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeControl control ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        Control = control
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeWasherUrl url ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        WasherUrl = url
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeSmartAbove watts ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        SmartAbove = watts
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeSlot slot ->
        let model' = {
            model with
                ActionSetting = { model.ActionSetting with Slot = slot }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ToggleTvInput identifier ->
        // Ticking every input again stores None, so inputs added to the TV later appear too.
        let all =
            match
                model.ActionSetting.AccessoryId
                |> Option.bind(fun id -> Map.tryFind id model.Accessories)
            with
            | Some tv ->
                TvInputs.inputsOf tv (model.Accessories |> Map.toSeq |> Seq.map snd)
                |> List.map(fun input -> input.Identifier)
            | None -> []

        let current = model.ActionSetting.InputIds |> Option.defaultValue(Array.ofList all)

        let toggled =
            if Array.contains identifier current then
                current |> Array.filter((<>) identifier)
            else
                Array.append current [| identifier |]

        let inputIds =
            if all |> List.forall(fun id -> Array.contains id toggled) then
                None
            else
                Some toggled

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        InputIds = inputIds
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.RenameTvInput(identifier, name) ->
        let others =
            model.ActionSetting.InputNames
            |> Option.defaultValue [||]
            |> Array.filter(fun n -> n.Id <> identifier)

        let names =
            if name.Trim() = "" then
                others
            else
                Array.append others [|
                    {
                        Domain.InputName.Id = identifier
                        Domain.InputName.Name = name
                    }
                |]

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        InputNames = if names.Length = 0 then None else Some names
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.MoveTvInput(identifier, delta) ->
        // The order is stored in full, from the TV's inputs as currently arranged.
        match
            model.ActionSetting.AccessoryId
            |> Option.bind(fun id -> Map.tryFind id model.Accessories)
        with
        | None -> model, Cmd.none
        | Some service ->
            let tv =
                (TvInputs.ofAccessories(model.Accessories |> Map.toArray |> Array.map snd))
                |> Map.tryFind service.uniqueId

            match tv with
            | None -> model, Cmd.none
            | Some tv ->
                let order =
                    TvInputs.arranged model.ActionSetting tv
                    |> List.map(fun input -> input.Identifier)
                    |> Array.ofList

                match Array.tryFindIndex ((=) identifier) order with
                | Some i when i + delta >= 0 && i + delta < order.Length ->
                    let moved = Array.copy order
                    moved[i] <- order[i + delta]
                    moved[i + delta] <- identifier

                    let model' = {
                        model with
                            ActionSetting = {
                                model.ActionSetting with
                                    InputOrder = Some moved
                            }
                    }

                    model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
                    model', Cmd.none
                | _ -> model, Cmd.none
    | PiMsg.LoadPowerDevices rescan ->
        let url = Domain.helperBase (Some model.ServerInfo) model.ActionSetting

        if url = "" then
            {
                model with
                    PowerDevices = Some(Error "Set the helper URL first")
            },
            Cmd.none
        else
            {
                model with
                    PowerDevicesLoading = true
            },
            Cmd.OfAsync.perform (fun () -> Energy.fetchPowerDevices url rescan) () PiMsg.SetPowerDevices
    | PiMsg.LoadSensors ->
        let url = Domain.helperBase (Some model.ServerInfo) model.ActionSetting

        if url = "" then
            {
                model with
                    Sensors = Some(Error "Set the helper URL first")
            },
            Cmd.none
        else
            model, Cmd.OfAsync.perform (fun () -> Sensors.fetch url true) () PiMsg.SetSensors
    | PiMsg.SetSensors result -> { model with Sensors = Some result }, Cmd.none
    | PiMsg.LoadLights ->
        let url = Domain.helperBase (Some model.ServerInfo) model.ActionSetting

        if url = "" then
            {
                model with
                    Lights = Some(Error "Set the helper URL first")
            },
            Cmd.none
        else
            model, Cmd.OfAsync.perform SceneStatus.fetchLights url PiMsg.SetLights
    | PiMsg.SetLights result -> { model with Lights = Some result }, Cmd.none
    | PiMsg.LearnLook(light, look) ->
        let url = Domain.helperBase (Some model.ServerInfo) model.ActionSetting

        {
            model with
                LightNote = "Saving the look…"
        },
        Cmd.OfAsync.perform (fun () -> SceneStatus.learnLook url light look) () PiMsg.LookLearned
    | PiMsg.LookLearned result ->
        if result = "" then
            { model with LightNote = "Look saved" }, Cmd.ofMsg PiMsg.LoadLights
        else
            { model with LightNote = result }, Cmd.none
    | PiMsg.ToggleSensorInList sensor ->
        let current = model.ActionSetting.SensorList |> Option.defaultValue [||]

        let list =
            if current |> Array.exists(fun p -> p.Id = sensor.Id) then
                current |> Array.filter(fun p -> p.Id <> sensor.Id)
            else
                Array.append current [|
                    {
                        Domain.PlugRef.Id = sensor.Id
                        Domain.PlugRef.Name = sensor.Name
                    }
                |]

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        SensorList = Some list
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.RenameSensor(sensorId, name) ->
        let others =
            model.ActionSetting.SensorNames
            |> Option.defaultValue [||]
            |> Array.filter(fun n -> n.Id <> sensorId)

        let names =
            if name.Trim() = "" then
                others
            else
                Array.append others [|
                    {
                        Domain.PlugRef.Id = sensorId
                        Domain.PlugRef.Name = name
                    }
                |]

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        SensorNames = if names.Length = 0 then None else Some names
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.LoadTvStatuses ->
        let url = Domain.helperBase (Some model.ServerInfo) model.ActionSetting

        if url = "" then
            {
                model with
                    TvStatuses = Some(Error "Set the helper URL first")
            },
            Cmd.none
        else
            model, Cmd.OfAsync.perform (fun () -> TvStatus.fetch url) () PiMsg.SetTvStatuses
    | PiMsg.SetTvStatuses result -> { model with TvStatuses = Some result }, Cmd.none
    | PiMsg.SelectStatusTv tvId ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        StatusTv = tvId
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.SelectStatusAtvInput inputId ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        StatusAtvInput = inputId
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.SelectStatusVolume uniqueId ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        StatusVolumeId = uniqueId
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.RenameStatusInput(inputId, name) ->
        let others =
            model.ActionSetting.StatusInputNames
            |> Option.defaultValue [||]
            |> Array.filter(fun n -> n.Id <> inputId)

        let names =
            if name.Trim() = "" then
                others
            else
                Array.append others [|
                    {
                        Domain.PlugRef.Id = inputId
                        Domain.PlugRef.Name = name
                    }
                |]

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        StatusInputNames = if names.Length = 0 then None else Some names
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.MoveStatusInput(inputId, delta) ->
        // The order is stored in full, from the TV's inputs as currently arranged.
        let tvs =
            match model.TvStatuses with
            | Some(Ok tvs) -> tvs
            | _ -> [||]

        match TvStatus.pick tvs model.ActionSetting.StatusTv with
        | None -> model, Cmd.none
        | Some tv ->
            let order =
                TvStatus.arranged model.ActionSetting.StatusInputOrder tv
                |> Array.map(fun i -> i.Id)

            match Array.tryFindIndex ((=) inputId) order with
            | Some i when i + delta >= 0 && i + delta < order.Length ->
                let moved = Array.copy order
                moved[i] <- order[i + delta]
                moved[i + delta] <- inputId

                let model' = {
                    model with
                        ActionSetting = {
                            model.ActionSetting with
                                StatusInputOrder = Some moved
                        }
                }

                model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
                model', Cmd.none
            | _ -> model, Cmd.none
    | PiMsg.ToggleStatusInput inputId ->
        let hidden = model.ActionSetting.StatusInputsHidden |> Option.defaultValue [||]

        let hidden =
            if Array.contains inputId hidden then
                hidden |> Array.filter((<>) inputId)
            else
                Array.append hidden [| inputId |]

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        StatusInputsHidden = if hidden.Length = 0 then None else Some hidden
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.SetPowerDevices result ->
        {
            model with
                PowerDevices = Some result
                PowerDevicesLoading = false
        },
        Cmd.none
    | PiMsg.TogglePowerDeviceInList device ->
        let current = model.ActionSetting.PowerDeviceList |> Option.defaultValue [||]

        let list =
            if current |> Array.exists(fun p -> p.Id = device.Id) then
                current |> Array.filter(fun p -> p.Id <> device.Id)
            else
                Array.append current [|
                    {
                        Domain.PlugRef.Id = device.Id
                        Domain.PlugRef.Name = device.Name
                    }
                |]

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        PowerDeviceList = Some list
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.SelectPowerDevice device ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        PowerDevice = device |> Option.map(fun d -> d.Id)
                        PowerDeviceName = device |> Option.map(fun d -> d.Name)
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.SelectKeyInput inputId ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        InputId = inputId
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ToggleEnergyReading reading ->
        // Ticking every reading again stores None (all).
        let all = Energy.readingKeys
        let current = model.ActionSetting.EnergyReadings |> Option.defaultValue all

        let toggled =
            if Array.contains reading current then
                current |> Array.filter((<>) reading)
            else
                all
                |> Array.filter(fun key -> key = reading || Array.contains key current)

        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        EnergyReadings = if toggled.Length = all.Length then None else Some toggled
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeHelperLogin(user, password) ->
        saveSharedHelper model {
            model.ServerInfo with
                HelperUser = user
                HelperPassword = password
        }
    | PiMsg.ChangeHelperUrl url ->
        saveSharedHelper model {
            model.ServerInfo with
                HelperUrl = url
        }
    | PiMsg.ChangeScene scene ->
        // The setup is shared (global settings): every Scene Status action and the Sensors
        // scene panel use it. Not saved before the globals arrive (that would wipe the login).
        if not model.GlobalsLoaded then
            model, Cmd.none
        else
            let serverInfo = {
                model.ServerInfo with
                    Scene = Some scene
            }

            model |> sdDispatch(PiCommand.SetGlobalSettings serverInfo)
            { model with ServerInfo = serverInfo }, Cmd.none
    | PiMsg.SelectMainSwitch uniqueId ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        MainSwitchId = uniqueId
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.SelectAcKey acKey ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        AcKey = acKey
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeNowPlayingDial(volumeStep, pressTurnSkip) ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        VolumeStep = volumeStep
                        PressTurnSkip = pressTurnSkip
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.ChangeNowPlayingKey(command, display, skipSeconds) ->
        let model' = {
            model with
                ActionSetting = {
                    model.ActionSetting with
                        KeyCommand = command
                        KeyDisplay = display
                        SkipSeconds = skipSeconds
                }
        }

        model |> sdDispatch(PiCommand.SetSettings model'.ActionSetting)
        model', Cmd.none
    | PiMsg.EmitEvent payload ->
        let delayedCmd(_: PiMsg -> unit) : unit =
            match model.Client, model.ActionSetting.AccessoryId, model.ActionSetting.CharacteristicType with
            | Ok client, Some selectedAccessoryId, Some characteristicType ->
                match model.ActionType with
                | Some Domain.ActionName.Switch ->
                    async {
                        match! client.GetAccessory selectedAccessoryId with
                        | Ok accessory ->
                            let! accessory' =
                                let ch = accessory |> getCharacteristic characteristicType
                                let currentValue = ch.value.Value :?> int
                                let targetValue = 1 - currentValue
                                client.SetAccessoryCharacteristic selectedAccessoryId characteristicType targetValue

                            match accessory' with
                            | Ok accessory' -> model |> sdDispatch(PiCommand.SendToPlugin accessory')
                            | Error e -> console.error e
                        | Error e -> console.error e
                    }
                    |> Async.StartImmediate
                | Some Domain.ActionName.Set ->
                    async {
                        let! accessory' =
                            let targetValue = model.ActionSetting.TargetValue.Value
                            client.SetAccessoryCharacteristic selectedAccessoryId characteristicType targetValue

                        match accessory' with
                        | Ok accessory' -> model |> sdDispatch(PiCommand.SendToPlugin accessory')
                        | Error e -> console.error e
                    }
                    |> Async.StartImmediate
                | Some Domain.ActionName.Adjust ->
                    let delta =
                        match payload with
                        | Some x -> x
                        | _ ->
                            console.error "adjust action without payload"
                            0

                    async {
                        match! client.GetAccessory selectedAccessoryId with
                        | Ok accessory ->
                            let! accessory' =
                                let ch = accessory |> getCharacteristic characteristicType
                                let currentValue = ch.value.Value :?> int
                                let step = ch.minStep.Value
                                let speed = model.ActionSetting.Speed |> Option.defaultValue 1

                                let targetValue =
                                    currentValue + delta * step * speed
                                    |> min ch.maxValue.Value
                                    |> max ch.minValue.Value

                                client.SetAccessoryCharacteristic selectedAccessoryId characteristicType targetValue

                            match accessory' with
                            | Ok accessory' -> model |> sdDispatch(PiCommand.SendToPlugin accessory')
                            | Error e -> console.error e
                        | Error e -> console.error e
                    }
                    |> Async.StartImmediate
                | _ -> console.error("Unexpected action ", model.ActionType)
            | _ -> ()

        model, Cmd.ofEffect delayedCmd
