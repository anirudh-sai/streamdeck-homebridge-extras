module StreamDeck.Homebridge.PluginAgent

open Browser.Dom
open StreamDeck.SDK
open StreamDeck.SDK.PluginModel
open StreamDeck.Homebridge
open System
open Fable.Core

/// A visible action whose display the poll keeps current (readout keys and dials, Adjust dials).
type TrackedAction = {
    Setting: Domain.ActionSetting
    IsEncoder: bool
    /// Signature of what is on the key now, so unchanged values are not re-sent.
    LastRendered: string
}

type PluginInnerState = {
    replyAgent: MailboxProcessor<PluginCommand>
    client: Client.HomebridgeClient option
    lastCharacteristicUpdate: DateTime
    lastSuccessfulUpdate: DateTime
    characteristics: Map<string * string, Client.AccessoryServiceCharacteristic>
    serviceNames: Map<string, string>
    visibleActions: Map<string, Domain.ActionSetting * int option>
    readouts: Map<string, TrackedAction>
    dials: Map<string, TrackedAction>
    nowPlaying: Map<string, TrackedAction>
    /// Values just set by a dial. The poll keeps these until Homebridge has caught up,
    /// so the display does not jump back to the old value mid-turn.
    optimisticUntil: Map<string * string, DateTime>
    lastTick: DateTime
    updateInterval: int
    stopTimer: (unit -> unit) option
}

/// Calls onTick every ms milliseconds and returns a function that stops it.
/// The timer runs in a Web Worker: the plugin lives in a hidden Chromium page, where
/// window.setInterval is throttled to about once a minute. Worker timers are not.
/// Falls back to window.setInterval if a worker cannot be created.
[<Emit("""(function (ms, onTick) {
    try {
        var src = "setInterval(function () { postMessage(0); }, " + ms + ");";
        var url = URL.createObjectURL(new Blob([src], { type: "text/javascript" }));
        var worker = new Worker(url);
        worker.onmessage = function () { onTick(); };
        return function () { worker.terminate(); URL.revokeObjectURL(url); };
    } catch (e) {
        console.warn("Worker timer unavailable, using setInterval", e);
        var id = setInterval(function () { onTick(); }, ms);
        return function () { clearInterval(id); };
    }
})($0, $1)""")>]
let private startTicker (ms: int) (onTick: unit -> unit) : (unit -> unit) = jsNative

/// How long a dial's own value wins over polled values after the last turn.
let private optimisticWindow = TimeSpan.FromSeconds 3.0

let private adjustFeedback (ch: Client.AccessoryServiceCharacteristic) (value: int) : obj =
    let minVal = ch.minValue |> Option.defaultValue 0
    let maxVal = ch.maxValue |> Option.defaultValue 100

    // Percent values (brightness, volume, fan speed...) show a % sign. HAP marks them with
    // the "percentage" unit; some plugins leave the unit out on a plain 0-100 range.
    let isPercent =
        ch.unit = Some "percentage"
        || (ch.unit.IsNone && minVal = 0 && maxVal = 100)

    box {|
        title = ch.description
        value = if isPercent then $"{value}%%" else string value
        indicator = {|
            value =
                if maxVal = minVal then
                    0
                else
                    (value - minVal) * 100 / (maxVal - minVal)
        |}
    |}

let private intValue(ch: Client.AccessoryServiceCharacteristic) =
    match ch.value with
    | Some(:? float as value) -> Some(int(Math.Round value))
    | Some(:? bool as value) -> Some(if value then 1 else 0)
    | _ -> None

let private helperUrl(settings: obj) =
    Domain.tryParse<Domain.ActionSetting> settings
    |> Option.bind(fun setting -> setting.HelperUrl)
    |> Option.defaultValue ""

let processKeyUp (state: PluginInnerState) (event: Dto.Event) (payload: Dto.ActionPayload) =
    let onError(message: string) =
        console.error message
        state.replyAgent.Post <| PluginCommand.LogMessage message
        state.replyAgent.Post <| PluginCommand.ShowAlert event.context

    async {
        match event.action with
        | Domain.ActionName.ConfigUi ->
            match state.client with
            | Some client -> state.replyAgent.Post <| PluginCommand.OpenUrl client.Host
            | _ -> onError "Global config is not provided"
        | Domain.ActionName.Switch ->
            let actionSettings = Domain.tryParse<Domain.ActionSetting> payload.settings

            match state.client, actionSettings with
            | Some client,
              Some {
                       AccessoryId = Some accessoryId
                       CharacteristicType = Some characteristicType
                   } ->
                match state.characteristics |> Map.tryFind(accessoryId, characteristicType) with
                | Some ch ->
                    let currentValue = ch.value.Value :?> int
                    let targetValue = 1 - currentValue

                    match! client.SetAccessoryCharacteristic accessoryId characteristicType targetValue with
                    | Ok accessory ->
                        let ch' = accessory |> PiUpdate.getCharacteristic characteristicType
                        let updatedValue = ch'.value.Value :?> int

                        if targetValue <> updatedValue then
                            state.replyAgent.Post <| PluginCommand.ShowAlert event.context
                    | Error e -> onError e
                | _ -> onError $"Cannot find characteristic by id '{accessoryId}, {characteristicType}'."
            | _ -> onError "Action is not properly configured"
        | Domain.ActionName.Set ->
            let actionSettings = Domain.tryParse<Domain.ActionSetting> payload.settings

            match state.client, actionSettings with
            | Some(client: Client.HomebridgeClient),
              Some {
                       AccessoryId = Some accessoryId
                       CharacteristicType = Some characteristicType
                       TargetValue = Some targetValue
                   } ->
                match! client.SetAccessoryCharacteristic accessoryId characteristicType targetValue with
                | Ok accessory ->
                    let ch = accessory |> PiUpdate.getCharacteristic characteristicType
                    let currentValue = ch.value.Value :?> float

                    if abs(targetValue - currentValue) > 1e-8 then
                        state.replyAgent.Post <| PluginCommand.ShowAlert event.context
                | Error e -> onError e
            | _ -> onError "Action is not properly configured"
        | Domain.ActionName.Readout
        | Domain.ActionName.AirQuality -> () // Display only; the key press just forces a refresh.
        | Domain.ActionName.NowPlaying -> NowPlaying.sendCommand(helperUrl payload.settings, "play_pause")
        | _ -> onError $"Action {event.action} is not yet supported"
    }

/// Handle dial rotation with fire-and-forget API calls and optimistic cache updates
let processDialRotate (state: PluginInnerState) (event: Dto.Event) (payload: Dto.DialRotatePayload) : PluginInnerState =
    let context = event.context

    match event.action with
    | Domain.ActionName.Adjust ->
        let actionSettings = Domain.tryParse<Domain.ActionSetting> payload.settings

        match state.client, actionSettings with
        | Some client,
          Some {
                   AccessoryId = Some accessoryId
                   CharacteristicType = Some characteristicType
               } ->
            match state.characteristics |> Map.tryFind(accessoryId, characteristicType) with
            | Some ch ->
                let currentValue = ch.value.Value :?> int
                let step = ch.minStep |> Option.defaultValue 1
                let speed = actionSettings.Value.Speed |> Option.defaultValue 1

                let targetValue =
                    currentValue + payload.ticks * step * speed
                    |> min(ch.maxValue |> Option.defaultValue 100)
                    |> max(ch.minValue |> Option.defaultValue 0)

                // Update UI immediately (optimistic)
                PluginCommand.SetFeedback(context, adjustFeedback ch targetValue)
                |> state.replyAgent.Post

                // Fire and forget - send the API request without awaiting
                async {
                    match! client.SetAccessoryCharacteristic accessoryId characteristicType targetValue with
                    | Ok _ -> ()
                    | Error e ->
                        console.error($"Dial rotation API error: {e}")
                        state.replyAgent.Post <| PluginCommand.LogMessage e
                }
                |> Async.StartImmediate

                // Update characteristics cache optimistically
                let updatedCh = {
                    ch with
                        value = Some(box targetValue)
                }

                let key = accessoryId, characteristicType

                {
                    state with
                        characteristics = state.characteristics |> Map.add key updatedCh
                        optimisticUntil = state.optimisticUntil |> Map.add key (DateTime.Now + optimisticWindow)
                        dials =
                            match state.dials |> Map.tryFind context with
                            | Some dial ->
                                state.dials
                                |> Map.add context {
                                    dial with
                                        LastRendered = string targetValue
                                }
                            | None -> state.dials
                }
            | None ->
                console.error $"Cannot find characteristic by id '{accessoryId}, {characteristicType}'."
                state
        | None, _ ->
            console.error "Homebridge client is not configured"
            state
        | _, _ ->
            console.error "Action is not properly configured for dial rotation"
            state
    | _ ->
        console.error $"Action {event.action} is not yet supported for dial rotation"
        state

let updateAccessories(state: PluginInnerState) =
    async {
        let now = DateTime.Now

        if now - state.lastCharacteristicUpdate < TimeSpan.FromSeconds 1.0 then
            return state
        else
            let! accessories =
                state.client
                |> Option.map(fun client -> client.GetAccessories())
                |> Option.defaultValue(async { return Error "Homedbridge client is not set yet" })

            match accessories with
            | Error e ->
                // Log the first failure only, not one line per poll while Homebridge is down.
                if state.lastSuccessfulUpdate >= state.lastCharacteristicUpdate then
                    console.error e

                    state.replyAgent.Post
                    <| PluginCommand.LogMessage $"Homebridge poll failed: {e}"

                return {
                    state with
                        lastCharacteristicUpdate = now
                }
            | Ok accessories ->
                let optimisticUntil =
                    state.optimisticUntil |> Map.filter(fun _ until -> until > now)

                let characteristics =
                    accessories
                    |> Array.collect(fun accessory ->
                        accessory.serviceCharacteristics
                        |> Array.map(fun characteristic ->
                            let key = accessory.uniqueId, characteristic.``type``

                            // A dial was just turned: keep its value until Homebridge reports it.
                            match optimisticUntil.ContainsKey key, state.characteristics |> Map.tryFind key with
                            | true, Some cached -> key, cached
                            | _ -> key, characteristic))
                    |> Map.ofArray

                let serviceNames =
                    accessories
                    |> Array.map(fun accessory -> accessory.uniqueId, accessory.serviceName)
                    |> Map.ofArray

                return {
                    state with
                        characteristics = characteristics
                        serviceNames = serviceNames
                        optimisticUntil = optimisticUntil
                        lastCharacteristicUpdate = now
                        lastSuccessfulUpdate = now
                }
    }

/// Redraws each visible Adjust dial when its value changed outside the dial
/// (Home app, automations, another control). Skips dials being turned right now.
let renderDials(state: PluginInnerState) =
    let dials =
        state.dials
        |> Map.map(fun context dial ->
            match dial.Setting.AccessoryId, dial.Setting.CharacteristicType with
            | Some accessoryId, Some characteristicType when
                not(state.optimisticUntil.ContainsKey(accessoryId, characteristicType))
                ->
                match state.characteristics |> Map.tryFind(accessoryId, characteristicType) with
                | Some ch ->
                    match intValue ch with
                    | Some value when string value <> dial.LastRendered ->
                        state.replyAgent.Post
                        <| PluginCommand.SetFeedback(context, adjustFeedback ch value)

                        {
                            dial with
                                LastRendered = string value
                        }
                    | _ -> dial
                | None -> dial
            | _ -> dial)

    { state with dials = dials }

/// Draws every visible readout whose displayed value changed since the last draw.
/// Values are greyed out when Homebridge has not answered for 3 poll intervals (at least 30 s).
let renderReadouts(state: PluginInnerState) =
    let staleAfter = TimeSpan.FromSeconds(float(max 30 (3 * state.updateInterval)))
    let stale = DateTime.Now - state.lastSuccessfulUpdate > staleAfter

    let readouts =
        state.readouts
        |> Map.map(fun context readout ->
            let setting = readout.Setting

            let reading, defaultLabel =
                match setting.AccessoryId, setting.CharacteristicType with
                | Some accessoryId, Some characteristicType ->
                    let reading =
                        state.characteristics
                        |> Map.tryFind(accessoryId, characteristicType)
                        |> Option.map Readout.describe
                        |> Option.defaultValue Readout.noData

                    let name =
                        state.serviceNames
                        |> Map.tryFind accessoryId
                        |> Option.defaultValue ""

                    reading, name
                | _ -> Readout.notConfigured, "Homebridge"

            let label =
                match setting.Label with
                | Some label when label.Trim() <> "" -> label
                | _ -> defaultLabel

            // An Air Quality dial shows the rating, PM2.5 and PM10 of the same sensor together.
            let airQuality =
                match setting.AccessoryId, setting.CharacteristicType with
                | Some accessoryId, Some "AirQuality" when readout.IsEncoder ->
                    let sibling characteristicType =
                        state.characteristics |> Map.tryFind(accessoryId, characteristicType)

                    match sibling "PM2_5Density", sibling "PM10Density" with
                    | None, None -> None
                    | pm25, pm10 ->
                        let describe = Option.map Readout.describe >> Option.defaultValue Readout.noData

                        Some(describe pm25, describe pm10)
                | _ -> None

            let signature =
                match airQuality with
                | Some(pm25, pm10) ->
                    $"aq|{label}|{reading.Text}|{reading.Level}|{pm25.Text}|{pm25.Level}|{pm10.Text}|{pm10.Level}|{stale}"
                | None -> $"{label}|{reading.Text}|{reading.Unit}|{reading.Level}|{stale}"

            if signature = readout.LastRendered then
                readout
            else
                if readout.IsEncoder then
                    let wasAirQuality = readout.LastRendered.StartsWith "aq|"

                    match airQuality with
                    | Some(pm25, pm10) ->
                        if not wasAirQuality then
                            state.replyAgent.Post
                            <| PluginCommand.SetFeedbackLayout(
                                context,
                                {
                                    Dto.SetFeedbackLayoutPayload.layout = Readout.AirQualityLayout
                                }
                            )

                        state.replyAgent.Post
                        <| PluginCommand.SetFeedback(context, Readout.airQualityFeedback label reading pm25 pm10 stale)
                    | None ->
                        // Back to the standard layout if this dial may have shown air quality before
                        // (LastRendered is cleared when its settings change).
                        if wasAirQuality || readout.LastRendered = "" then
                            state.replyAgent.Post
                            <| PluginCommand.SetFeedbackLayout(
                                context,
                                {
                                    Dto.SetFeedbackLayoutPayload.layout = "$A1"
                                }
                            )

                        state.replyAgent.Post
                        <| PluginCommand.SetFeedback(context, Readout.feedback label reading stale)
                else
                    let image: Dto.SetImagePayload = {
                        image = Readout.renderKey label reading stale
                        target = None
                        state = None
                    }

                    state.replyAgent.Post <| PluginCommand.SetImage(context, image)

                {
                    readout with
                        LastRendered = signature
                })

    { state with readouts = readouts }

/// Fetches from the Now Playing helper (once per helper URL) and redraws each
/// Now Playing key or dial strip whose image would change.
let renderNowPlaying(state: PluginInnerState) =
    async {
        let infos = ref Map.empty
        let actions = ref state.nowPlaying

        for context, action in Map.toList state.nowPlaying do
            let url = action.Setting.HelperUrl |> Option.defaultValue ""

            let! info =
                match infos.Value |> Map.tryFind url with
                | Some info -> async { return info }
                | None ->
                    async {
                        let! info = NowPlaying.fetchInfo url |> Async.AwaitPromise
                        infos.Value <- infos.Value |> Map.add url info
                        return info
                    }

            let width = if action.IsEncoder then 200 else 144
            let signature = NowPlaying.signature(info, width)

            if signature <> action.LastRendered then
                if action.IsEncoder then
                    let replyAgent = state.replyAgent

                    let showFrame(frame: string) =
                        replyAgent.Post
                        <| PluginCommand.SetFeedback(context, box {| canvas = frame |})

                    let! image =
                        NowPlaying.renderDial(info, url, context, showFrame)
                        |> Async.AwaitPromise

                    showFrame image
                else
                    let! image = NowPlaying.renderKey(info, url) |> Async.AwaitPromise

                    let payload: Dto.SetImagePayload = {
                        image = image
                        target = None
                        state = None
                    }

                    state.replyAgent.Post <| PluginCommand.SetImage(context, payload)

                actions.Value <-
                    actions.Value
                    |> Map.add context { action with LastRendered = signature }

        return {
            state with
                nowPlaying = actions.Value
        }
    }

let updateActions(state: PluginInnerState) =
    async {
        let! state = updateAccessories state

        let visibleActions =
            state.visibleActions
            |> Map.map(fun context value ->
                match value with
                | {
                      AccessoryId = Some accessoryId
                      CharacteristicType = Some characteristicType
                  },
                  Some actionState ->
                    match state.characteristics |> Map.tryFind(accessoryId, characteristicType) with
                    | Some ch when ch.value.IsSome ->
                        let chValue = ch.value.Value :?> int

                        if actionState <> chValue then
                            state.replyAgent.Post <| PluginCommand.SetState(context, chValue)
                            fst value, Some chValue
                        else
                            value
                    | _ -> value
                | _ -> value)

        return!
            {
                state with
                    visibleActions = visibleActions
            }
            |> renderReadouts
            |> renderDials
            |> renderNowPlaying
    }

let private forceRefresh(state: PluginInnerState) = {
    state with
        lastCharacteristicUpdate = DateTime.MinValue
}


let createPluginAgent() : MailboxProcessor<PluginEvent> =
    let mutable agent: MailboxProcessor<PluginEvent> option = None

    let updateTimer(state: PluginInnerState) =
        state.stopTimer |> Option.iter(fun stop -> stop())

        let stopTimer =
            if state.updateInterval = 0 then
                None
            else
                startTicker (1000 * state.updateInterval) (fun () -> agent.Value.Post PluginEvent.SystemDidWakeUp)
                |> Some

        {
            state with
                stopTimer = stopTimer
                lastTick = DateTime.Now
        }

    /// Starts the poll timer if it is not running. Page changes fire WillAppear per key,
    /// and restarting the timer on each one would be wasteful.
    let ensureTimer(state: PluginInnerState) =
        if state.stopTimer.IsNone then updateTimer state else state

    /// Logs polls that arrive much later than the interval (throttled timer or system sleep).
    let checkTickDelay(state: PluginInnerState) =
        let now = DateTime.Now
        let gap = now - state.lastTick

        if
            state.updateInterval > 0
            && state.stopTimer.IsSome
            && gap > TimeSpan.FromSeconds(float(2 * state.updateInterval + 2))
        then
            let message =
                $"Poll delayed: {int gap.TotalSeconds} s since the last one (interval {state.updateInterval} s)"

            console.warn message
            state.replyAgent.Post <| PluginCommand.LogMessage message

        { state with lastTick = now }

    let track (event: Dto.Event) (payload: Dto.ActionPayload) (actions: Map<string, TrackedAction>) =
        let setting =
            Domain.tryParse<Domain.ActionSetting> payload.settings
            |> Option.defaultValue Domain.emptyActionSetting

        // The Air Quality action always reads the sensor's rating (plus its PM values).
        let setting =
            if event.action = Domain.ActionName.AirQuality then
                {
                    setting with
                        CharacteristicType = Some "AirQuality"
                }
            else
                setting

        actions
        |> Map.add event.context {
            Setting = setting
            IsEncoder = payload.controller = "Encoder"
            LastRendered = ""
        }


    agent <-
        MailboxProcessor.Start(fun inbox ->
            let rec idle() =
                async {
                    let! msg = inbox.Receive()

                    match msg with
                    | PluginEvent.Connected(_, replyAgent) ->
                        replyAgent.Post <| PluginCommand.GetGlobalSettings

                        let state = {
                            replyAgent = replyAgent
                            client = None
                            lastCharacteristicUpdate = DateTime.MinValue
                            lastSuccessfulUpdate = DateTime.MinValue
                            characteristics = Map.empty
                            serviceNames = Map.empty
                            visibleActions = Map.empty
                            readouts = Map.empty
                            dials = Map.empty
                            nowPlaying = Map.empty
                            optimisticUntil = Map.empty
                            lastTick = DateTime.Now
                            updateInterval = 0
                            stopTimer = None
                        }

                        return! loop state
                    | _ ->
                        console.warn($"Idle plugin agent received unexpected message %A{msg}", msg)
                        return! idle()
                }

            and loop state =
                async {
                    let! msg = inbox.Receive()
                    console.log($"Plugin message is: %A{msg}", msg)

                    match msg with
                    | PluginEvent.DidReceiveGlobalSettings settings ->
                        let state =
                            match Domain.tryParse<Domain.GlobalSettings> settings with
                            | Some(Value = settings) ->
                                {
                                    state with
                                        client = Some(Client.HomebridgeClient settings)
                                        updateInterval = settings.UpdateInterval
                                }
                                |> updateTimer
                            | _ -> state

                        return! loop state
                    | PluginEvent.KeyUp(event, payload) ->
                        let state =
                            if Domain.ActionName.isReadout event.action then
                                forceRefresh state
                            else
                                state

                        let! state = updateActions state
                        do! processKeyUp state event payload
                        return! loop state
                    | PluginEvent.DialDown(event, _)
                    | PluginEvent.TouchTap(event, _) when Domain.ActionName.isReadout event.action ->
                        let! state = updateActions(forceRefresh state)
                        return! loop state
                    | PluginEvent.DialDown(event, _)
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.NowPlaying ->
                        match state.nowPlaying |> Map.tryFind event.context with
                        | Some action ->
                            let url = action.Setting.HelperUrl |> Option.defaultValue ""
                            NowPlaying.sendCommand(url, "play_pause")
                        | None -> ()

                        return! loop state
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.NowPlaying ->
                        // One volume step per tick, capped so a fast spin does not blast the volume.
                        let url = helperUrl payload.settings
                        let command = if payload.ticks > 0 then "volume_up" else "volume_down"

                        for _ in 1 .. min 5 (abs payload.ticks) do
                            NowPlaying.sendCommand(url, command)

                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.NowPlaying ->
                        let! state =
                            {
                                state with
                                    nowPlaying = state.nowPlaying |> track event payload
                            }
                            |> updateActions

                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when Domain.ActionName.isReadout event.action ->
                        // The property inspector changed the accessory, characteristic or label.
                        let! state =
                            {
                                state with
                                    readouts = state.readouts |> track event payload
                            }
                            |> updateActions

                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.Adjust ->
                        let! state =
                            {
                                state with
                                    dials = state.dials |> track event payload
                            }
                            |> updateActions

                        return! loop state
                    | PluginEvent.DialRotate(event, payload) ->
                        // Handle dial rotation synchronously with fire-and-forget API calls
                        // No updateActions call - use cached values for responsiveness
                        let state = processDialRotate state event payload
                        return! loop state
                    | PluginEvent.SystemDidWakeUp ->
                        // Fake action triggered by timer to update buttons state
                        let! state = updateActions(checkTickDelay state)
                        return! loop state
                    | PluginEvent.WillAppear(event, payload) ->
                        let! state = updateActions state
                        let actionSetting = Domain.tryParse<Domain.ActionSetting> payload.settings

                        let state =
                            {
                                state with
                                    visibleActions =
                                        match actionSetting with
                                        | Some(Value = actionSetting) when event.action = Domain.ActionName.Switch ->
                                            state.visibleActions
                                            |> Map.add event.context (actionSetting, payload.state)
                                        | _ -> state.visibleActions
                                    readouts =
                                        if Domain.ActionName.isReadout event.action then
                                            state.readouts |> track event payload
                                        else
                                            state.readouts
                                    dials =
                                        if event.action = Domain.ActionName.Adjust then
                                            state.dials |> track event payload
                                        else
                                            state.dials
                                    nowPlaying =
                                        if event.action = Domain.ActionName.NowPlaying then
                                            state.nowPlaying |> track event payload
                                        else
                                            state.nowPlaying
                            }
                            |> ensureTimer
                            |> renderReadouts
                            |> renderDials

                        let! state = renderNowPlaying state
                        return! loop state
                    | PluginEvent.WillDisappear(event, _) ->
                        let actions = state.visibleActions |> Map.remove event.context
                        let readouts = state.readouts |> Map.remove event.context
                        let dials = state.dials |> Map.remove event.context
                        let nowPlaying = state.nowPlaying |> Map.remove event.context
                        NowPlaying.forgetDial event.context

                        let stopTimer =
                            match state.stopTimer with
                            | Some stop when
                                actions.IsEmpty
                                && readouts.IsEmpty
                                && dials.IsEmpty
                                && nowPlaying.IsEmpty
                                ->
                                stop()
                                None
                            | other -> other

                        let state = {
                            state with
                                visibleActions = actions
                                readouts = readouts
                                dials = dials
                                nowPlaying = nowPlaying
                                stopTimer = stopTimer
                        }

                        return! loop state
                    | _ -> return! loop state
                }

            idle())
        |> Some

    agent.Value
