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

/// An input switch the plugin asked for. Shown as current until Homebridge reports it
/// (webOS takes a moment), or, when the TV was off, sent once the TV has turned on.
type PendingInput = {
    Target: int
    Until: DateTime
    /// False while waiting for the TV to turn on.
    Sent: bool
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
    tvActions: Map<string, TrackedAction>
    /// Every TV in the last successful poll, by Television service uniqueId.
    tvs: Map<string, TvInputs.Tv>
    /// TV Input dials being turned: index into the dial's input list, and when the highlight lapses.
    tvCursors: Map<string, int * DateTime>
    /// Input switches in flight, by TV uniqueId.
    tvPending: Map<string, PendingInput>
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
        | Domain.ActionName.NowPlaying ->
            let setting =
                Domain.tryParse<Domain.ActionSetting> payload.settings
                |> Option.defaultValue Domain.emptyActionSetting

            match setting.KeyCommand |> Option.defaultValue "play_pause" with
            | "none" -> ()
            | "skip_forward"
            | "skip_backward" as command ->
                let seconds = setting.SkipSeconds |> Option.defaultValue 10
                NowPlaying.sendCommand(helperUrl payload.settings, $"{command}?seconds={seconds}")
            | command -> NowPlaying.sendCommand(helperUrl payload.settings, command)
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
                        tvs = TvInputs.ofAccessories accessories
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

            let display = action.Setting.KeyDisplay |> Option.defaultValue "artwork"
            let command = action.Setting.KeyCommand |> Option.defaultValue "play_pause"
            let seconds = action.Setting.SkipSeconds |> Option.defaultValue 10

            let signature =
                if action.IsEncoder then
                    NowPlaying.signature(info, 200)
                else
                    NowPlaying.keySignature(info, display, command, seconds)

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
                    let! image =
                        NowPlaying.renderKeyFor(info, url, display, command, seconds)
                        |> Async.AwaitPromise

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

// TV Input ------------------------------------------------------------------

/// How long a dial's highlighted input stays up without a press.
let private cursorTimeout = TimeSpan.FromSeconds 6.0
/// How long a switched input is shown as current while webOS catches up.
let private switchSettle = TimeSpan.FromSeconds 8.0
/// How long to wait for a TV that was off to come on before giving up on the switch.
let private wakeTimeout = TimeSpan.FromSeconds 60.0
/// Chips that fit on the dial strip; longer lists scroll with the highlight.
let private maxChips = 5

let private tvFor (state: PluginInnerState) (setting: Domain.ActionSetting) =
    setting.AccessoryId |> Option.bind(fun id -> Map.tryFind id state.tvs)

let private tvTitle (setting: Domain.ActionSetting) (tv: TvInputs.Tv) =
    match setting.Label with
    | Some label when label.Trim() <> "" -> label
    | _ -> tv.Name

/// The input to show as current: a switch just sent wins until Homebridge reports it.
let private shownInput (state: PluginInnerState) (tv: TvInputs.Tv) =
    match state.tvPending |> Map.tryFind tv.UniqueId with
    | Some pending when pending.Sent && pending.Until > DateTime.Now -> Some pending.Target
    | _ -> tv.ActiveIdentifier

let private isWaking (state: PluginInnerState) (tv: TvInputs.Tv) =
    match state.tvPending |> Map.tryFind tv.UniqueId with
    | Some pending -> not pending.Sent && pending.Until > DateTime.Now
    | None -> false

let private validCursor (state: PluginInnerState) (context: string) (count: int) =
    match state.tvCursors |> Map.tryFind context with
    | Some(index, until) when until > DateTime.Now && index < count -> Some index
    | _ -> None

/// First chip shown on the strip, keeping the focused input in view.
let private chipWindowStart (count: int) (focus: int) =
    if count <= maxChips then
        0
    else
        focus - maxChips / 2 |> min(count - maxChips) |> max 0

let private dialFocus (state: PluginInnerState) (context: string) (tv: TvInputs.Tv) (inputs: TvInputs.TvInput[]) =
    let current = shownInput state tv

    validCursor state context inputs.Length
    |> Option.orElse(
        inputs
        |> Array.tryFindIndex(fun input -> Some input.Identifier = current)
    )
    |> Option.defaultValue 0

let private dialModel (state: PluginInnerState) (context: string) (setting: Domain.ActionSetting) : obj =
    match tvFor state setting with
    | None ->
        box {|
            title = "TV Input"
            on = false
            headline = ""
            browsing = false
            message =
                if setting.AccessoryId.IsSome then
                    "TV not found"
                else
                    "Pick a TV"
            chips = [||]
        |}
    | Some tv ->
        let inputs = TvInputs.selected setting.InputIds tv |> Array.ofList
        let current = shownInput state tv
        let cursor = validCursor state context inputs.Length

        let activeIndex =
            inputs
            |> Array.tryFindIndex(fun input -> Some input.Identifier = current)

        let start = chipWindowStart inputs.Length (dialFocus state context tv inputs)

        let chips =
            inputs
            |> Array.skip start
            |> Array.truncate maxChips
            |> Array.mapi(fun i input -> {|
                name = input.Name
                active = tv.IsOn && Some input.Identifier = current
                cursor = cursor = Some(start + i)
            |})

        let headline =
            match cursor |> Option.orElse activeIndex with
            | Some index -> inputs[index].Name
            | None -> ""

        let message =
            if inputs.Length = 0 then "No inputs"
            elif cursor.IsSome then ""
            elif isWaking state tv then "Turning on…"
            elif not tv.IsOn then "TV off"
            elif activeIndex.IsNone then "Other source" // an app that is not one of the inputs
            else ""

        box {|
            title = tvTitle setting tv
            on = tv.IsOn
            headline = headline
            browsing = cursor.IsSome
            message = message
            chips = chips
        |}

let private keyModel (state: PluginInnerState) (setting: Domain.ActionSetting) : obj =
    let model title on name active message dots =
        box {|
            title = title
            on = on
            name = name
            active = active
            message = message
            dots = dots
        |}

    match tvFor state setting with
    | None ->
        let message =
            if setting.AccessoryId.IsSome then
                "TV not found"
            else
                "Pick a TV"

        model "TV Input" false "" false message [||]
    | Some tv ->
        let title = tvTitle setting tv
        let current = shownInput state tv

        match setting.InputId with
        | Some id ->
            // A key for one input: lit while that input is on screen.
            match tv.Inputs |> List.tryFind(fun input -> input.Identifier = id) with
            | Some input -> model title tv.IsOn input.Name (tv.IsOn && current = Some id) "" [||]
            | None -> model title tv.IsOn "" false "Input not found" [||]
        | None ->
            // A "next input" key: the current input and a dot per input.
            let inputs = TvInputs.selected setting.InputIds tv

            let currentInput =
                inputs |> List.tryFind(fun input -> Some input.Identifier = current)

            let message =
                if inputs.IsEmpty then "No inputs"
                elif isWaking state tv then "Turning on…"
                elif not tv.IsOn then "TV off"
                elif currentInput.IsNone then "Other source"
                else ""

            let dots =
                inputs
                |> List.map(fun input -> tv.IsOn && Some input.Identifier = current)
                |> Array.ofList

            let name =
                currentInput
                |> Option.map(fun input -> input.Name)
                |> Option.defaultValue ""

            model title tv.IsOn name false message dots

/// Redraws each TV Input dial and key whose image would change.
let renderTvActions(state: PluginInnerState) =
    let actions =
        state.tvActions
        |> Map.map(fun context action ->
            let model =
                if action.IsEncoder then
                    dialModel state context action.Setting
                else
                    keyModel state action.Setting

            let signature = TvInputCanvas.signature model

            if signature = action.LastRendered then
                action
            else
                if action.IsEncoder then
                    state.replyAgent.Post
                    <| PluginCommand.SetFeedback(
                        context,
                        box {|
                            canvas = TvInputCanvas.renderDial model
                        |}
                    )
                else
                    let image: Dto.SetImagePayload = {
                        image = TvInputCanvas.renderKey model
                        target = None
                        state = None
                    }

                    state.replyAgent.Post <| PluginCommand.SetImage(context, image)

                { action with LastRendered = signature })

    { state with tvActions = actions }

/// Sends one characteristic write; a failure shows the alert triangle on the action and is logged.
let private sendTv (state: PluginInnerState) (context: string) (tv: TvInputs.Tv) (characteristic: string) (value: int) =
    match state.client with
    | Some client ->
        async {
            match! client.SetAccessoryCharacteristic tv.UniqueId characteristic value with
            | Ok _ -> ()
            | Error e ->
                console.error e

                state.replyAgent.Post
                <| PluginCommand.LogMessage $"TV Input: {characteristic} failed: {e}"

                state.replyAgent.Post <| PluginCommand.ShowAlert context
        }
        |> Async.StartImmediate
    | None -> state.replyAgent.Post <| PluginCommand.ShowAlert context

/// Switches the TV to an input. A TV that is off is turned on first; the switch follows
/// once a poll sees it on (see applyPendingInputs).
let private switchTo (state: PluginInnerState) (context: string) (tv: TvInputs.Tv) (identifier: int) =
    let now = DateTime.Now

    let pending =
        if tv.IsOn then
            sendTv state context tv "ActiveIdentifier" identifier

            {
                Target = identifier
                Until = now + switchSettle
                Sent = true
            }
        else
            sendTv state context tv "Active" 1

            {
                Target = identifier
                Until = now + wakeTimeout
                Sent = false
            }

    {
        state with
            tvPending = state.tvPending |> Map.add tv.UniqueId pending
            tvCursors = state.tvCursors |> Map.remove context
    }

/// After each poll: sends switches that were waiting for the TV to turn on, and drops
/// switches Homebridge has caught up with or that timed out.
let private applyPendingInputs(state: PluginInnerState) =
    let now = DateTime.Now

    let pending =
        state.tvPending
        |> Map.toList
        |> List.choose(fun (tvId, pending) ->
            match state.tvs |> Map.tryFind tvId with
            | _ when pending.Until <= now -> None
            | Some tv when pending.Sent && tv.ActiveIdentifier = Some pending.Target -> None
            | Some tv when not pending.Sent && tv.IsOn ->
                sendTv state "" tv "ActiveIdentifier" pending.Target

                Some(
                    tvId,
                    {
                        pending with
                            Sent = true
                            Until = now + switchSettle
                    }
                )
            | _ -> Some(tvId, pending))
        |> Map.ofList

    { state with tvPending = pending }

let private tvActionFor (state: PluginInnerState) (context: string) =
    state.tvActions
    |> Map.tryFind context
    |> Option.bind(fun action -> tvFor state action.Setting |> Option.map(fun tv -> action, tv))

/// Dial turn: moves the highlight through the inputs, wrapping around.
let private moveTvCursor (state: PluginInnerState) (context: string) (ticks: int) =
    match tvActionFor state context with
    | Some(action, tv) ->
        let inputs = TvInputs.selected action.Setting.InputIds tv |> Array.ofList
        let count = inputs.Length

        if count = 0 then
            state
        else
            let current = shownInput state tv

            let from =
                match validCursor state context count with
                | Some index -> index
                | None ->
                    match
                        inputs
                        |> Array.tryFindIndex(fun input -> Some input.Identifier = current)
                    with
                    | Some index -> index
                    | None -> if ticks > 0 then -1 else count // first turn lands on the first or last input

            let index = ((from + ticks) % count + count) % count

            {
                state with
                    tvCursors =
                        state.tvCursors
                        |> Map.add context (index, DateTime.Now + cursorTimeout)
            }
    | None -> state

/// Dial press: switches to the highlighted input. With nothing highlighted, turns a TV that is off on.
let private pressTvDial (state: PluginInnerState) (context: string) =
    match tvActionFor state context with
    | Some(action, tv) ->
        let inputs = TvInputs.selected action.Setting.InputIds tv |> Array.ofList

        match validCursor state context inputs.Length with
        | Some index -> switchTo state context tv inputs[index].Identifier
        | None ->
            if not tv.IsOn then
                sendTv state context tv "Active" 1

            state
    | None ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

/// Strip tap: switches to the tapped input. A tap above the chip row acts like a press.
let private tapTvDial (state: PluginInnerState) (context: string) (tapPos: int[]) =
    match tvActionFor state context with
    | Some(action, tv) when tapPos.Length >= 2 && tapPos[1] >= 60 ->
        let inputs = TvInputs.selected action.Setting.InputIds tv |> Array.ofList

        if inputs.Length = 0 then
            state
        else
            let start = chipWindowStart inputs.Length (dialFocus state context tv inputs)
            let shown = min maxChips (inputs.Length - start)

            let slot =
                (tapPos[0] - TvInputCanvas.chipLeft) * shown / TvInputCanvas.chipWidth
                |> max 0
                |> min(shown - 1)

            switchTo state context tv inputs[start + slot].Identifier
    | _ -> pressTvDial state context

/// Key press (also from a multi-action): the chosen input, or the next one.
let private pressTvKey (state: PluginInnerState) (context: string) (settings: obj) =
    let setting =
        Domain.tryParse<Domain.ActionSetting> settings
        |> Option.defaultValue Domain.emptyActionSetting

    match tvFor state setting with
    | Some tv ->
        match setting.InputId with
        | Some id -> switchTo state context tv id
        | None when not tv.IsOn ->
            sendTv state context tv "Active" 1
            state
        | None ->
            match TvInputs.selected setting.InputIds tv with
            | [] -> state
            | inputs ->
                let current = shownInput state tv

                let next =
                    match
                        inputs
                        |> List.tryFindIndex(fun input -> Some input.Identifier = current)
                    with
                    | Some index -> inputs[(index + 1) % inputs.Length]
                    | None -> inputs.Head

                switchTo state context tv next.Identifier
    | None ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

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
            |> applyPendingInputs
            |> renderReadouts
            |> renderDials
            |> renderTvActions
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
                            tvActions = Map.empty
                            tvs = Map.empty
                            tvCursors = Map.empty
                            tvPending = Map.empty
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
                    | PluginEvent.KeyUp(event, payload) when event.action = Domain.ActionName.TvInput ->
                        let state = pressTvKey state event.context payload.settings |> renderTvActions

                        return! loop state
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.TvInput ->
                        let state = moveTvCursor state event.context payload.ticks |> renderTvActions

                        return! loop state
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.TvInput ->
                        let state = pressTvDial state event.context |> renderTvActions
                        return! loop state
                    | PluginEvent.TouchTap(event, payload) when event.action = Domain.ActionName.TvInput ->
                        let state = tapTvDial state event.context payload.tapPos |> renderTvActions

                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.TvInput ->
                        let! state =
                            {
                                state with
                                    tvActions = state.tvActions |> track event payload
                                    tvCursors = state.tvCursors |> Map.remove event.context
                            }
                            |> updateActions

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
                                    tvActions =
                                        if event.action = Domain.ActionName.TvInput then
                                            state.tvActions |> track event payload
                                        else
                                            state.tvActions
                            }
                            |> ensureTimer
                            |> renderReadouts
                            |> renderDials
                            |> renderTvActions

                        let! state = renderNowPlaying state
                        return! loop state
                    | PluginEvent.WillDisappear(event, _) ->
                        let actions = state.visibleActions |> Map.remove event.context
                        let readouts = state.readouts |> Map.remove event.context
                        let dials = state.dials |> Map.remove event.context
                        let nowPlaying = state.nowPlaying |> Map.remove event.context
                        let tvActions = state.tvActions |> Map.remove event.context
                        NowPlaying.forgetDial event.context

                        let stopTimer =
                            match state.stopTimer with
                            | Some stop when
                                actions.IsEmpty
                                && readouts.IsEmpty
                                && dials.IsEmpty
                                && nowPlaying.IsEmpty
                                && tvActions.IsEmpty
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
                                tvActions = tvActions
                                tvCursors = state.tvCursors |> Map.remove event.context
                                stopTimer = stopTimer
                        }

                        return! loop state
                    | _ -> return! loop state
                }

            idle())
        |> Some

    agent.Value
