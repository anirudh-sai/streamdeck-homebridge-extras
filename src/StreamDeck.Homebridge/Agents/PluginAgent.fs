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

/// An AC being turned on from the dial while its main switch was off: the plug goes on
/// first, then the AC is told to start once it has had time to come back online.
type AcPendingOn = {
    /// The dial that asked, for the alert if it never comes on.
    Context: string
    /// Give up (alert and log) after this.
    Until: DateTime
    /// When the poll first saw the main switch on.
    MainOnAt: DateTime option
    /// Last time "on" was sent to the AC.
    LastSent: DateTime option
}

/// Fan setting a purifier is being moved to. Commands go out one at a time and each is
/// checked against a fresh read before the next (see the "pusync" Timer).
type PurifierTarget = {
    /// The dial or key that set it, for the alert if it is never reached.
    Context: string
    Auto: bool
    Level: int
    /// Newest change wins: a Timer for an older version is ignored.
    Version: int
    /// Commands sent for this target so far.
    Sent: int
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
    acActions: Map<string, TrackedAction>
    /// Every AC in the last successful poll, by HeaterCooler uniqueId.
    acLayouts: Map<string, Climate.AcLayout>
    /// AC dials being turned: the set temperature is highlighted until then.
    acAdjusting: Map<string, DateTime>
    /// AC dials turned while pressed (fan speed): their release must not toggle power.
    acPressTurned: Set<string>
    /// AC dials showing "Turn off the AC?": a tap turns it off, turning right dismisses.
    acConfirmOff: Set<string>
    /// ACs waiting to be turned on after their main switch, by HeaterCooler uniqueId.
    acPendingOn: Map<string, AcPendingOn>
    /// AC strips tapped once and waiting to see whether a second tap follows: the tap's
    /// number. A Timer event with the same number means it was a single tap.
    acTapPending: Map<string, int>
    purifierActions: Map<string, TrackedAction>
    /// Every air purifier in the last successful poll, by AirPurifier uniqueId.
    purifierLayouts: Map<string, Purifier.PurifierLayout>
    /// Purifier strips: the info page each shows. It stays until the next tap, and is kept
    /// when the dial goes off screen (Stream Deck page change).
    purifierPages: Map<string, int>
    /// Purifier dials turned while pressed (Night mode): their release must not toggle power.
    purifierPressTurned: Set<string>
    /// Purifier strips tapped once, waiting for a possible second tap (see acTapPending).
    purifierTapPending: Map<string, int>
    /// Purifier info keys: which reading each one shows.
    purifierKeyInfo: Map<string, int>
    /// Fan settings being applied, by AirPurifier uniqueId. Shown on the strip until done.
    purifierTargets: Map<string, PurifierTarget>
    energyActions: Map<string, TrackedAction>
    /// TV Status actions (LG TV status through the helper).
    tvStatusActions: Map<string, TrackedAction>
    /// Scene Status actions (scene dispatcher switches in Homebridge).
    sceneActions: Map<string, TrackedAction>
    /// Washer keys and dials (homebridge-samsung-washer-local's status JSON).
    washerActions: Map<string, TrackedAction>
    /// Where each service lives, for reading it from its bridge: "ip:port" and accessory id.
    serviceBridges: Map<string, string * int>
    /// Values just set by a dial. The poll keeps these until Homebridge has caught up,
    /// so the display does not jump back to the old value mid-turn.
    optimisticUntil: Map<string * string, DateTime>
    lastTick: DateTime
    updateInterval: int
    /// The shared settings (Homebridge login, helper), once Stream Deck has sent them.
    globals: Domain.GlobalSettings option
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

/// When a slow timer tick was last logged.
let mutable private tickSlowLogged = DateTime.MinValue

/// Calls onDone once after ms milliseconds. Runs in a Web Worker for the same reason as
/// startTicker: window.setTimeout in the hidden plugin page fires late. Short delays
/// (double-tap window, temperature send) must be on time.
/// One shared Worker runs every delay (a new Worker per delay cost memory on every dial tick).
[<Emit("""(function (ms, onDone) {
    var t = globalThis.__homebridgeDelays;
    if (!t) {
        t = globalThis.__homebridgeDelays = { worker: null, next: 1, pending: new Map() };
        try {
            var src = "onmessage = function (e) { var d = e.data; setTimeout(function () { postMessage(d.id); }, d.ms); };";
            var url = URL.createObjectURL(new Blob([src], { type: "text/javascript" }));
            t.worker = new Worker(url);
            t.worker.onmessage = function (e) {
                var done = t.pending.get(e.data);
                t.pending.delete(e.data);
                if (done) done();
            };
        } catch (e) {
            t.worker = null;
        }
    }
    if (!t.worker) { setTimeout(onDone, ms); return; }
    var id = t.next++;
    t.pending.set(id, onDone);
    t.worker.postMessage({ id: id, ms: ms });
})($0, $1)""")>]
let private afterDelay (ms: int) (onDone: unit -> unit) : unit = jsNative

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

let private npInfos = System.Collections.Generic.Dictionary<string, obj>()

/// Apple Music is playing (on the Apple TV, com.apple.TVMusic): only there do the track keys skip
/// tracks.
[<Emit("(function (i) { var a = ((i || {}).appId || '').toLowerCase(); return a.indexOf('com.apple.') === 0 && a.indexOf('music') >= 0; })($0)")>]
let private npIsAppleMusic(info: obj) : bool = jsNative

let private npMusicAt(url: string) =
    match npInfos.TryGetValue url with
    | true, info -> npIsAppleMusic info
    | _ -> false

/// Previous / next: a track skip in Apple Music; anything else (videos) 10 s back / forward.
let private npTrackCommand (url: string) (command: string) =
    match command with
    | "next" when not(npMusicAt url) -> "skip_forward?seconds=10"
    | "previous" when not(npMusicAt url) -> "skip_backward?seconds=10"
    | c -> c

let private helperUrl (state: PluginInnerState) (settings: obj) =
    Domain.tryParse<Domain.ActionSetting> settings
    |> Option.map(Domain.helperBase state.globals)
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
                NowPlaying.sendCommand(helperUrl state payload.settings, $"{command}?seconds={seconds}")
            | command ->
                let url = helperUrl state payload.settings
                NowPlaying.sendCommand(url, npTrackCommand url command)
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

/// The Homebridge poll runs in the background: the agent goes on handling presses and
/// turns meanwhile, and the answer is applied when it arrives ("hbdata").
let mutable private hbInFlight = false

/// Each Homebridge service's iid on its bridge (the helper reads switches over HAP by it).
let private serviceIids = System.Collections.Generic.Dictionary<string, int>()

let mutable private hbPending: Result<StreamDeck.Homebridge.Client.AccessoryDetails[], string> option =
    None

let private postHomebridgeData = ref(fun () -> ())

/// The fans used as a volume ("Volume from" in TV Status and Now Playing: the Apple TV's volume
/// as a fan), as the readers of the volume note them.
let private volumeFanIds = System.Collections.Generic.HashSet<string>()

/// Notes a fan as a volume (see keepVolume).
let private noteVolumeFan(id: string option) =
    id |> Option.iter(volumeFanIds.Add >> ignore)

/// The Apple TV now and then reports its volume as 50 (on an app or playback change) while the
/// volume heard has not changed, and reports the real one again at the next press. For a volume
/// fan a jump straight to 50 from a level more than 3 away is that report: keep the last level,
/// so the strip and the next turn start from the volume heard.
let private keepVolume
    (key: string * string)
    (incoming: Client.AccessoryServiceCharacteristic)
    (cached: Client.AccessoryServiceCharacteristic option)
    =
    let level(ch: Client.AccessoryServiceCharacteristic) =
        match ch.value with
        | Some(:? float as f) -> Some f
        | _ -> None

    match key, cached with
    | (id, "RotationSpeed"), Some cached when volumeFanIds.Contains id ->
        match level incoming, level cached with
        | Some 50.0, Some last when abs(last - 50.0) > 3.0 -> cached
        | _ -> incoming
    | _ -> incoming

let updateAccessories(state: PluginInnerState) =
    async {
        let now = DateTime.Now

        match hbPending with
        | None ->
            if
                not hbInFlight
                && now - state.lastCharacteristicUpdate >= TimeSpan.FromSeconds 0.8
            then
                let fetch =
                    state.client
                    |> Option.map(fun client -> client.GetAccessories())
                    |> Option.defaultValue(async { return Error "Homedbridge client is not set yet" })

                hbInFlight <- true

                async {
                    let! result = fetch |> Async.Catch

                    let result =
                        match result with
                        | Choice1Of2 r -> r
                        | Choice2Of2 e -> Error e.Message

                    hbPending <- Some result
                    hbInFlight <- false
                    postHomebridgeData.Value()
                }
                |> Async.StartImmediate

            return state
        | Some accessories ->
            hbPending <- None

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
                            | _, cached -> key, keepVolume key characteristic cached))
                    |> Map.ofArray

                let serviceNames =
                    accessories
                    |> Array.map(fun accessory -> accessory.uniqueId, accessory.serviceName)
                    |> Map.ofArray

                for accessory in accessories do
                    serviceIids[accessory.uniqueId] <- accessory.iid

                return {
                    state with
                        characteristics = characteristics
                        serviceNames = serviceNames
                        tvs = TvInputs.ofAccessories accessories
                        acLayouts = Climate.layoutsOf accessories
                        purifierLayouts = Purifier.layoutsOf accessories
                        serviceBridges =
                            accessories
                            |> Array.map(fun a -> a.uniqueId, ($"{a.instance.ipAddress}:{a.instance.port}", a.aid))
                            |> Map.ofArray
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
                        <| PluginCommand.SetFeedback(
                            context,
                            // Scroll frames for text that does not fit go straight to the strip.
                            Readout.airQualityFeedback
                                context
                                (fun canvas ->
                                    state.replyAgent.Post
                                    <| PluginCommand.SetFeedback(context, box {| canvas = canvas |}))
                                label
                                reading
                                pm25
                                pm10
                                stale
                        )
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

// TV Status: the helper's /tv answer per helper URL, fetched in the background like the
// energy readings, and a "tvstatus" Timer event redraws when one arrives.
let private tvStatusResults =
    System.Collections.Generic.Dictionary<string, Result<TvStatus.Tv[], string> * DateTime>()

let private tvStatusInFlight = System.Collections.Generic.HashSet<string>()

/// The TV a Now Playing dial uses (its TV setting, else the first), from the last /tv answer for
/// its helper; asks the helper again in the background when that answer is stale.
let private npTv (updateInterval: int) (url: string) (setting: Domain.ActionSetting) =
    let cached =
        match tvStatusResults.TryGetValue url with
        | true, value -> Some value
        | _ -> None

    let stale =
        cached
        |> Option.forall(fun (_, at) ->
            (DateTime.Now - at).TotalSeconds
            >= max 1.0 (float updateInterval - 0.5))

    if url <> "" && stale && not(tvStatusInFlight.Contains url) then
        tvStatusInFlight.Add url |> ignore

        async {
            let! result = TvStatus.fetch url
            tvStatusResults[url] <- (result, DateTime.Now)
            tvStatusInFlight.Remove url |> ignore
        }
        |> Async.StartImmediate

    match cached with
    | Some(Ok tvs, _) -> TvStatus.pick tvs setting.StatusTv |> Option.filter(fun tv -> tv.On)
    | _ -> None

// Now Playing dials: when a turn's Volume screen ends (shown for a moment, as on TV Status).
let private npVolumeFlash =
    System.Collections.Generic.Dictionary<string, DateTime>()

// Now Playing dials with the Shuffle / Repeat picker open (a long touch): the picked row
// (0 Shuffle, 1 Repeat) and until when it stays open untouched.
let private npPick = System.Collections.Generic.Dictionary<string, int * DateTime>()
let private npPickSeconds = 6.0

// A change just sent from the picker, shown until the helper reports it: (kind, value, until).
let private npPickSent =
    System.Collections.Generic.Dictionary<string, string * string * DateTime>()

[<Emit("(typeof ($0 || {}).shuffle === 'string' ? $0.shuffle : '')")>]
let private npShuffleOf(info: obj) : string = jsNative

[<Emit("(typeof ($0 || {}).repeat === 'string' ? $0.repeat : '')")>]
let private npRepeatOf(info: obj) : string = jsNative

[<Emit("(($0 || {}).canShuffle === true)")>]
let private npCanShuffle(info: obj) : bool = jsNative

[<Emit("(($0 || {}).canRepeat === true)")>]
let private npCanRepeat(info: obj) : bool = jsNative

[<Emit("(typeof ($0 || {}).app === 'string' ? $0.app : '')")>]
let private npPickAppOf(info: obj) : string = jsNative

/// AutoPlay as the helper reads it ("on", "off"; "" unknown). Shown only: not settable remotely.
[<Emit("(typeof ($0 || {}).autoplay === 'string' ? $0.autoplay : '')")>]
let private npAutoplayOf(info: obj) : string = jsNative

/// The picker's rows: AutoPlay (a status only), Shuffle and Repeat.
let private npPickRows = 3

/// Shuffle and repeat now: a change just sent wins until the helper reports it (4 s at most).
let private npShuffleRepeat (context: string) (info: obj) =
    let shuffle = npShuffleOf info
    let repeat = npRepeatOf info

    match npPickSent.TryGetValue context with
    | true, (kind, value, until) when until > DateTime.Now ->
        if kind = "shuffle" && shuffle <> value then
            value, repeat
        elif kind = "repeat" && repeat <> value then
            shuffle, value
        else
            npPickSent.Remove context |> ignore
            shuffle, repeat
    | _ -> shuffle, repeat

/// The picker's drawing model.
let private npPickModel (context: string) (info: obj) (index: int) : obj =
    let shuffle, repeat = npShuffleRepeat context info
    let canShuffle = npCanShuffle info
    let canRepeat = npCanRepeat info

    let title =
        match npPickAppOf info with
        | "" -> "Now Playing"
        | app -> app

    let autoplayRow(picked: bool) =
        box {|
            kind = "autoplay"
            name = "AutoPlay"
            value =
                (match npAutoplayOf info with
                 | "on" -> "ON"
                 | "off" -> "OFF"
                 | _ -> "N/A")
            on = (npAutoplayOf info = "on")
            picked = picked
            available = (npAutoplayOf info <> "")
            statusOnly = true
        |}

    if not canShuffle && not canRepeat && npAutoplayOf info <> "" then
        // Shuffle and repeat not offered now: AutoPlay's state alone.
        box {|
            title = title
            message = ""
            rows = [| autoplayRow true |]
        |}
    elif not canShuffle && not canRepeat then
        box {|
            title = title
            rows = [||]
            message = "No shuffle or repeat"
        |}
    else
        box {|
            title = title
            message = ""
            rows = [|
                autoplayRow(index = 0)
                box {|
                    kind = "shuffle"
                    name = "Shuffle"
                    value = (if shuffle = "on" then "ON" else "OFF")
                    on = (shuffle = "on")
                    picked = (index = 1)
                    available = canShuffle
                |}
                box {|
                    kind = "repeat"
                    name = "Repeat"
                    value =
                        (match repeat with
                         | "all" -> "ALL"
                         | "one" -> "ONE"
                         | _ -> "OFF")
                    on = (repeat = "all" || repeat = "one")
                    picked = (index = 2)
                    available = canRepeat
                |}
            |]
        |}

/// The picker's picked row changed (Shuffle or Repeat): sends it and shows the new state at once.
let private npPickToggle (context: string) (url: string) (info: obj) (index: int) =
    let shuffle, repeat = npShuffleRepeat context info

    if index = 1 && npCanShuffle info then
        npPickSent[context] <- ("shuffle", (if shuffle = "on" then "off" else "on"), DateTime.Now.AddSeconds 4.0)
        NowPlaying.sendCommand(url, "shuffle")
    elif index = 2 && npCanRepeat info then
        let next =
            match repeat with
            | "all" -> "one"
            | "one" -> "off"
            | _ -> "all"

        npPickSent[context] <- ("repeat", next, DateTime.Now.AddSeconds 4.0)
        NowPlaying.sendCommand(url, "repeat")

// Now Playing dials: the last helper answer per URL (redraws right after a turn use it),
// the volume a turn has just set (shown until the helper catches up), and the press state for
// press-and-turn skipping.
let private npInFlight = System.Collections.Generic.HashSet<string>()
let private postNpRedraw = ref(fun () -> ())
let mutable private npRedrawPending = false

let private npVolumeShown =
    System.Collections.Generic.Dictionary<string, float * DateTime>()

let private npPressed = System.Collections.Generic.HashSet<string>()
let private npPressTurned = System.Collections.Generic.HashSet<string>()
let private npLastSkip = System.Collections.Generic.Dictionary<string, DateTime>()

/// The volume from elsewhere (a Homebridge fan, the TV): the TV's mute still shows.
[<Emit("Object.assign({}, $0, { volume: $1 })")>]
let private withVolume (info: obj) (volume: float) : obj = jsNative

/// A dial turn's volume estimate: turning unmutes.
/// The picture's format on the TV ("dv": Dolby Vision), for the badge on the cover keys.
[<Emit("Object.assign({}, $0, { videoFormat: $1 })")>]
let private withVideoFormat (info: obj) (format: string) : obj = jsNative

[<Emit("Object.assign({}, $0, { volume: $1, muted: false })")>]
let private withTurnedVolume (info: obj) (volume: float) : obj = jsNative

[<Emit("(($0 || {}).muted === true)")>]
let private mutedOf(info: obj) : bool = jsNative

[<Emit("(typeof ($0 || {}).app === 'string' ? $0.app : '')")>]
let private appOf(info: obj) : string = jsNative

[<Emit("(typeof ($0 || {}).volume === 'number' ? $0.volume : null)")>]
let private volumeOf(info: obj) : float option = jsNative

/// Fetches from the Now Playing helper (once per helper URL) and redraws each
/// Now Playing key or dial strip whose image would change. cached: redraw from the last
/// answer instead of asking the helper (right after a dial turn).
let renderNowPlayingWith (cached: bool) (state: PluginInnerState) =
    async {
        let infos = ref Map.empty
        let actions = ref state.nowPlaying

        for context, action in Map.toList state.nowPlaying do
            let url = Domain.helperBase state.globals action.Setting

            let! info =
                match infos.Value |> Map.tryFind url with
                | Some info -> async { return info }
                | None when cached && npInfos.ContainsKey url -> async { return npInfos[url] }
                // A known answer: drawn at once; a fresh one is read in the background and
                // redraws when it arrives (the agent does not wait on the helper).
                | None when npInfos.ContainsKey url ->
                    if not(npInFlight.Contains url) then
                        npInFlight.Add url |> ignore

                        async {
                            let! info = NowPlaying.fetchInfo url |> Async.AwaitPromise |> Async.Catch

                            match info with
                            | Choice1Of2 info -> npInfos[url] <- info
                            | Choice2Of2 _ -> ()

                            npInFlight.Remove url |> ignore
                            postNpRedraw.Value()
                        }
                        |> Async.StartImmediate

                    infos.Value <- infos.Value |> Map.add url npInfos[url]
                    async { return npInfos[url] }
                | None ->
                    async {
                        let! info = NowPlaying.fetchInfo url |> Async.AwaitPromise
                        infos.Value <- infos.Value |> Map.add url info
                        npInfos[url] <- info
                        return info
                    }

            // The TV (dials only): with the sound on its speakers (eARC off) the volume is its own.
            let tv =
                if action.IsEncoder then
                    npTv state.updateInterval url action.Setting
                else
                    None

            let tvSpeakers = tv |> Option.exists TvStatus.onTvSpeakers

            // The volume: a Homebridge fan's rotation speed when one is picked (e.g. the HomePod
            // volume exposed as a fan) and the sound is not on the TV speakers; else the TV's
            // (helper), with a dial turn's estimate for a while.
            noteVolumeFan action.Setting.AccessoryId

            let homebridgeVolume =
                if tvSpeakers then
                    None
                else
                    action.Setting.AccessoryId
                    |> Option.bind(fun id -> Climate.number state.characteristics id "RotationSpeed")

            let info =
                match homebridgeVolume, tv with
                | Some volume, _ -> withVolume info volume
                | None, Some tv when tvSpeakers && tv.Volume.IsSome ->
                    match npVolumeShown.TryGetValue context with
                    | true, (volume, until) when until > DateTime.Now -> withTurnedVolume info volume
                    | _ -> withVolume info tv.Volume.Value
                | None, _ ->
                    match npVolumeShown.TryGetValue context with
                    | true, (volume, until) when until > DateTime.Now && volumeOf info |> Option.isSome ->
                        withTurnedVolume info volume
                    | true, _ ->
                        npVolumeShown.Remove context |> ignore
                        info
                    | _ -> info

            let display = action.Setting.KeyDisplay |> Option.defaultValue "artwork"

            // The 2 x 2 cover: Dolby Vision on the TV shows its mark on the top-right key.
            let info =
                match display with
                | "tl"
                | "tr"
                | "bl"
                | "br" when not action.IsEncoder ->
                    match npTv state.updateInterval url action.Setting with
                    | Some t when t.DynamicRange = Some "Dolby Vision" -> withVideoFormat info "dv"
                    | _ -> info
                | _ -> info

            let command = action.Setting.KeyCommand |> Option.defaultValue "play_pause"
            let seconds = action.Setting.SkipSeconds |> Option.defaultValue 10

            let signature =
                if action.IsEncoder then
                    NowPlaying.signature(info, 200)
                else
                    NowPlaying.keySignature(info, display, command, seconds)

            // The Shuffle / Repeat picker (a long touch), while it is open.
            let picker =
                match npPick.TryGetValue context with
                | true, (index, until) when action.IsEncoder && until > DateTime.Now ->
                    Some(npPickModel context info index)
                | true, _ ->
                    npPick.Remove context |> ignore
                    None
                | _ -> None

            // A turn shows the Volume screen for a moment (TV Status's), then the track again.
            let flash =
                match npVolumeFlash.TryGetValue context with
                | true, until when picker.IsNone && action.IsEncoder && until > DateTime.Now ->
                    // Where the sound goes, as on TV Status: the TV's eARC and output; with no
                    // TV on, the fan picked as the volume (a HomePod).
                    let earc, sound =
                        match tv with
                        | Some tv -> TvStatus.soundOf None tv
                        | None ->
                            "",
                            action.Setting.AccessoryId
                            |> Option.bind(fun id -> state.serviceNames |> Map.tryFind id)
                            |> Option.defaultValue ""

                    let title =
                        match appOf info with
                        | "" -> "Now Playing"
                        | app -> app

                    Some(TvStatus.volumeScreen title (volumeOf info) (mutedOf info) earc sound)
                | _ -> None

            let signature =
                match picker, flash with
                | Some model, _ -> "pick:" + JS.JSON.stringify model
                | _, Some model -> "flash:" + TvStatus.signature model
                | _ -> signature

            if signature <> action.LastRendered && picker.IsSome then
                NowPlaying.forgetDial context

                state.replyAgent.Post
                <| PluginCommand.SetFeedback(
                    context,
                    box {|
                        canvas = NowPlaying.renderPicker picker.Value
                    |}
                )

                actions.Value <-
                    actions.Value
                    |> Map.add context { action with LastRendered = signature }
            elif signature <> action.LastRendered && flash.IsSome then
                // The track's scroll would draw over it; it starts again after the flash.
                NowPlaying.forgetDial context

                state.replyAgent.Post
                <| PluginCommand.SetFeedback(
                    context,
                    box {|
                        canvas = TvStatus.renderDial flash.Value
                    |}
                )

                actions.Value <-
                    actions.Value
                    |> Map.add context { action with LastRendered = signature }
            elif signature <> action.LastRendered then
                if action.IsEncoder then
                    let replyAgent = state.replyAgent

                    let showFrame(frame: string) =
                        replyAgent.Post
                        <| PluginCommand.SetFeedback(context, box {| canvas = frame |})

                        match NowPlaying.takeScrollStats() with
                        | "" -> ()
                        | stats -> replyAgent.Post <| PluginCommand.LogMessage stats

                    let! image =
                        NowPlaying.renderDial(info, url, context, showFrame)
                        |> Async.AwaitPromise

                    // Mid-scroll the scroll draws every frame (with this info).
                    if not(NowPlaying.isScrolling context) then
                        showFrame image
                else
                    let replyAgent = state.replyAgent

                    let showKey(frame: string) =
                        replyAgent.Post
                        <| PluginCommand.SetImage(
                            context,
                            {
                                image = frame
                                target = None
                                state = None
                            }
                        )

                        match NowPlaying.takeScrollStats() with
                        | "" -> ()
                        | stats -> replyAgent.Post <| PluginCommand.LogMessage stats

                    let! image =
                        NowPlaying.renderKeyFor(info, url, display, command, seconds, context, showKey)
                        |> Async.AwaitPromise

                    let payload: Dto.SetImagePayload = {
                        image = image
                        target = None
                        state = None
                    }

                    if not(NowPlaying.isScrolling context) then
                        state.replyAgent.Post <| PluginCommand.SetImage(context, payload)

                actions.Value <-
                    actions.Value
                    |> Map.add context { action with LastRendered = signature }

        return {
            state with
                nowPlaying = actions.Value
        }
    }

let renderNowPlaying = renderNowPlayingWith false

/// A fan's rotation speed (e.g. the HomePod volume) was just set from one dial: redraw at once
/// every Adjust dial on it and every Now Playing strip that shows it as its volume, without
/// waiting for the poll. Strips are drawn in the background, so the agent never waits.
let private showFanVolume (state: PluginInnerState) (accessoryId: string) (value: int) =
    let key = accessoryId, "RotationSpeed"

    let dials =
        match state.characteristics |> Map.tryFind key with
        | Some ch ->
            state.dials
            |> Map.map(fun context dial ->
                if
                    dial.Setting.AccessoryId = Some accessoryId
                    && dial.Setting.CharacteristicType = Some "RotationSpeed"
                    && dial.LastRendered <> string value
                then
                    state.replyAgent.Post
                    <| PluginCommand.SetFeedback(context, adjustFeedback ch value)

                    {
                        dial with
                            LastRendered = string value
                    }
                else
                    dial)
        | None -> state.dials

    for KeyValue(context, action) in state.nowPlaying do
        let flashing =
            match npVolumeFlash.TryGetValue context with
            | true, until -> until > DateTime.Now
            | _ -> false

        if
            action.IsEncoder
            && action.Setting.AccessoryId = Some accessoryId
            && not flashing
            && not(npPick.ContainsKey context)
        then
            let url = Domain.helperBase state.globals action.Setting

            match npInfos.TryGetValue url with
            | true, info ->
                let replyAgent = state.replyAgent
                let info = withVolume info (float value)

                async {
                    let! image =
                        NowPlaying.renderDial(
                            info,
                            url,
                            context,
                            fun frame ->
                                replyAgent.Post
                                <| PluginCommand.SetFeedback(context, box {| canvas = frame |})
                        )
                        |> Async.AwaitPromise

                    replyAgent.Post
                    <| PluginCommand.SetFeedback(context, box {| canvas = image |})
                }
                |> Async.StartImmediate
            | _ -> ()

    { state with dials = dials }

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
        let inputs = TvInputs.selected setting tv |> Array.ofList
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
            match
                TvInputs.arranged setting tv
                |> List.tryFind(fun input -> input.Identifier = id)
            with
            | Some input -> model title tv.IsOn input.Name (tv.IsOn && current = Some id) "" [||]
            | None -> model title tv.IsOn "" false "Input not found" [||]
        | None ->
            // A "next input" key: the current input and a dot per input.
            let inputs = TvInputs.selected setting tv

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
        let inputs = TvInputs.selected action.Setting tv |> Array.ofList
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

/// Dial released after press-and-turn: switches to the input picked while held.
/// A plain press (no turn) does nothing.
let private releaseTvDial (state: PluginInnerState) (context: string) =
    match tvActionFor state context with
    | Some(action, tv) ->
        let inputs = TvInputs.selected action.Setting tv |> Array.ofList

        match validCursor state context inputs.Length with
        | Some index -> switchTo state context tv inputs[index].Identifier
        | None -> state
    | None -> state

/// Strip tap above the chips: turns a TV that is off on.
let private pressTvDial (state: PluginInnerState) (context: string) =
    match tvActionFor state context with
    | Some(action, tv) ->
        let inputs = TvInputs.selected action.Setting tv |> Array.ofList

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
        let inputs = TvInputs.selected action.Setting tv |> Array.ofList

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
            match TvInputs.selected setting tv with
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

// AC --------------------------------------------------------------------------

/// How long a value set from the Stream Deck wins over polled values. LG ThinQ goes
/// through LG's cloud, so Homebridge can take a few seconds to report the change.
let private acWindow = TimeSpan.FromSeconds 8.0
/// Set temperature changes are sent once the dial stops for this long (ms), so a fast
/// turn is one request to LG, not one per click.
let private acSendDelay = 700
/// How long the set temperature stays highlighted after a turn.
let private acAdjustHighlight = TimeSpan.FromSeconds 2.0

let private acLayoutFor (state: PluginInnerState) (setting: Domain.ActionSetting) =
    setting.AccessoryId
    |> Option.bind(fun id -> Map.tryFind id state.acLayouts)

let private acTitle (setting: Domain.ActionSetting) (layout: Climate.AcLayout) =
    match setting.Label with
    | Some label when label.Trim() <> "" -> label
    | _ -> layout.Name

let private degrees(value: float option) =
    value
    |> Option.map(fun t -> if t = Math.Floor t then $"{int t}°" else sprintf "%.1f°" t)

/// Fan speed step: one level on a small scale (LG: 1 to 5), a quarter on a percent scale.
let private fanStep(max: int) =
    if max > 10 then float max / 4.0 else 1.0

let private fanModel(view: Climate.AcView) =
    match view.FanSpeed with
    | Some level ->
        let step = fanStep view.FanMax

        box {|
            level = level / step
            max = float view.FanMax / step
            auto = view.FanAuto = Some true
        |}
    | None -> null

/// True when the action has a main switch and Homebridge reports it off. A switch with
/// no data (missing, unreachable) does not count as off: the controls stay usable.
let private mainOff (state: PluginInnerState) (setting: Domain.ActionSetting) =
    match setting.MainSwitchId with
    | Some id -> Climate.number state.characteristics id "On" = Some 0.0
    | None -> false

let private mainName (state: PluginInnerState) (setting: Domain.ActionSetting) =
    setting.MainSwitchId
    |> Option.bind(fun id -> state.serviceNames |> Map.tryFind id)
    |> Option.defaultValue "Main switch"

let private acDialModel (state: PluginInnerState) (context: string) (setting: Domain.ActionSetting) : obj =
    match acLayoutFor state setting with
    | None ->
        box {|
            title = "AC"
            on = false
            mode = ""
            message =
                if setting.AccessoryId.IsSome then
                    "AC not found"
                else
                    "Pick an AC"
        |}
    | Some layout ->
        let view = Climate.view state.characteristics layout

        box {|
            title = acTitle setting layout
            on = view.IsOn
            mode = view.Mode
            target = degrees view.Target
            room = degrees view.Room
            fan = fanModel view
            swing = view.Swing
            swingLabel = view.SwingLabel
            jet = view.Jet
            jetLabel = view.JetLabel
            light = view.Light
            adjusting =
                state.acAdjusting
                |> Map.tryFind context
                |> Option.exists(fun until -> until > DateTime.Now)
            mainOff = mainOff state setting
            mainName = mainName state setting
            starting = not view.IsOn && state.acPendingOn.ContainsKey layout.UniqueId
            confirmOff = view.IsOn && state.acConfirmOff.Contains context
            message = ""
        |}

let private acKeyModel (state: PluginInnerState) (setting: Domain.ActionSetting) : obj =
    let message text =
        box {|
            kind = "power"
            title = "AC"
            on = false
            message = text
        |}

    match acLayoutFor state setting with
    | None ->
        message(
            if setting.AccessoryId.IsSome then
                "AC not found"
            else
                "Pick an AC"
        )
    | Some layout ->
        let view = Climate.view state.characteristics layout
        let key = setting.AcKey |> Option.defaultValue "power"

        let model kind lit label =
            box {|
                kind = kind
                title = acTitle setting layout
                on = view.IsOn
                lit = lit
                mode = view.Mode
                target = degrees view.Target
                room = degrees view.Room
                fan = fanModel view
                label = label
                mainOff = mainOff state setting
                mainName = mainName state setting
                message = ""
            |}

        match key with
        | "power" -> model "power" view.IsOn ""
        | "temp_up"
        | "temp_down" -> model key false ""
        | "fan" -> model "fan" false ""
        | "swing" -> model "toggle" (view.Swing = Some true) view.SwingLabel
        | "jet" -> model "toggle" (view.Jet = Some true) view.JetLabel
        | "light" -> model "toggle" (view.Light = Some true) "Display"
        | _ when key.StartsWith "switch:" ->
            let switchId = key.Substring 7

            match view.Switches |> List.tryFind(fun (id, _, _) -> id = switchId) with
            | Some(_, name, on) -> model "toggle" on name
            | None -> message "Button not found"
        | _ -> message "Set up the key"

/// Redraws each AC dial and key whose image would change.
let renderAcActions(state: PluginInnerState) =
    let actions =
        state.acActions
        |> Map.map(fun context action ->
            let model =
                if action.IsEncoder then
                    acDialModel state context action.Setting
                else
                    acKeyModel state action.Setting

            let signature = Climate.signature model

            if signature = action.LastRendered then
                action
            else
                if action.IsEncoder then
                    state.replyAgent.Post
                    <| PluginCommand.SetFeedback(context, box {| canvas = Climate.renderDial model |})
                else
                    let image: Dto.SetImagePayload = {
                        image = Climate.renderKey model
                        target = None
                        state = None
                    }

                    state.replyAgent.Post <| PluginCommand.SetImage(context, image)

                { action with LastRendered = signature })

    { state with acActions = actions }

/// Sends one write. A failure shows the alert triangle on the action and is logged.
let private sendAc
    (state: PluginInnerState)
    (context: string)
    (uniqueId: string)
    (characteristic: string)
    (value: float)
    =
    match state.client with
    | Some client ->
        async {
            match! client.SetAccessoryCharacteristic uniqueId characteristic (box value) with
            | Ok _ -> ()
            | Error e ->
                console.error e

                state.replyAgent.Post
                <| PluginCommand.LogMessage $"AC: {characteristic} failed: {e}"

                state.replyAgent.Post <| PluginCommand.ShowAlert context
        }
        |> Async.StartImmediate
    | None -> state.replyAgent.Post <| PluginCommand.ShowAlert context

/// Latest pending write per characteristic: a delayed send goes out only if no newer one replaced it.
let private acSendVersions = Collections.Generic.Dictionary<string, int>()

let private sendAcLater state context uniqueId characteristic value =
    let key = uniqueId + "|" + characteristic

    let version =
        match acSendVersions.TryGetValue key with
        | true, v -> v + 1
        | _ -> 1

    acSendVersions[key] <- version

    afterDelay acSendDelay (fun () ->
        if acSendVersions[key] = version then
            sendAc state context uniqueId characteristic value)

/// Shows a value at once and keeps it until Homebridge catches up (or acWindow passes).
let private setAcLocal (state: PluginInnerState) (uniqueId: string) (characteristic: string) (value: float) =
    let key = uniqueId, characteristic

    match state.characteristics |> Map.tryFind key with
    | Some ch -> {
        state with
            characteristics =
                state.characteristics
                |> Map.add key { ch with value = Some(box value) }
            optimisticUntil = state.optimisticUntil |> Map.add key (DateTime.Now + acWindow)
      }
    | None -> state

/// Sets a value now: shown at once, sent at once.
let private writeAc state context uniqueId characteristic value =
    sendAc state context uniqueId characteristic value
    setAcLocal state uniqueId characteristic value

let private acFor (state: PluginInnerState) (context: string) =
    state.acActions
    |> Map.tryFind context
    |> Option.bind(fun action -> acLayoutFor state action.Setting)

let private acSettingFor (state: PluginInnerState) (context: string) =
    state.acActions
    |> Map.tryFind context
    |> Option.map(fun action -> action.Setting)
    |> Option.defaultValue Domain.emptyActionSetting

/// Turns the AC's main switch on. Shown on at once; the controls come back straight away.
let private turnMainOn (state: PluginInnerState) (context: string) (setting: Domain.ActionSetting) =
    match setting.MainSwitchId with
    | Some id -> writeAc state context id "On" 1.0
    | None -> state

/// After the main switch comes on, wait this long before telling the AC to start (it has
/// to boot and reconnect to LG's cloud), retry this often, and give up after acWakeTimeout.
let private acBootDelay = TimeSpan.FromSeconds 10.0
let private acRetryEvery = TimeSpan.FromSeconds 15.0
let private acWakeTimeout = TimeSpan.FromSeconds 120.0

/// Like sendAc, but a failure is only logged: used for retries while the AC is still
/// coming online, when a failed attempt is expected.
let private sendAcQuietly (state: PluginInnerState) (uniqueId: string) (characteristic: string) (value: float) =
    match state.client with
    | Some client ->
        async {
            match! client.SetAccessoryCharacteristic uniqueId characteristic (box value) with
            | Ok _ -> ()
            | Error e -> console.warn $"AC start attempt: {e}"
        }
        |> Async.StartImmediate
    | None -> ()

let private acIsOn (state: PluginInnerState) (layout: Climate.AcLayout) =
    Climate.number state.characteristics layout.UniqueId "Active" = Some 1.0

/// Press and turn right while the AC is off. With the main switch off, the plug goes on
/// first and the AC follows once it is back online (see applyAcPending).
let private startAc
    (state: PluginInnerState)
    (context: string)
    (setting: Domain.ActionSetting)
    (layout: Climate.AcLayout)
    =
    if mainOff state setting then
        let state = turnMainOn state context setting

        {
            state with
                acPendingOn =
                    state.acPendingOn
                    |> Map.add layout.UniqueId {
                        Context = context
                        Until = DateTime.Now + acWakeTimeout
                        MainOnAt = None
                        LastSent = None
                    }
        }
    else
        writeAc state context layout.UniqueId "Active" 1.0

/// True when the fan is on a manual speed at (or below) the lowest step.
let private fanAtLowest (state: PluginInnerState) (layout: Climate.AcLayout) =
    let step = fanStep(Climate.maxFanSpeed state.characteristics layout)

    let isAuto =
        layout.FanId
        |> Option.exists(fun fanId -> Climate.number state.characteristics fanId "TargetFanState" = Some 1.0)

    match Climate.number state.characteristics layout.UniqueId "RotationSpeed" with
    | Some level -> not isAuto && level <= step + 0.01
    | None -> not isAuto

/// After each poll: starts ACs whose main switch has come on, retrying until the AC
/// reports on. Gives up after acWakeTimeout with the alert triangle and a log line,
/// so a failed start is never silent.
let private applyAcPending(state: PluginInnerState) =
    let now = DateTime.Now

    let pending =
        state.acPendingOn
        |> Map.toList
        |> List.choose(fun (acId, pending) ->
            if Climate.number state.characteristics acId "Active" = Some 1.0 then
                None // it is on: done
            elif pending.Until <= now then
                let message = "AC: did not come on after its main switch was turned on"
                console.error message
                state.replyAgent.Post <| PluginCommand.LogMessage message
                state.replyAgent.Post <| PluginCommand.ShowAlert pending.Context
                None
            else
                let mainOn =
                    state.acActions
                    |> Map.tryFind pending.Context
                    |> Option.bind(fun action -> action.Setting.MainSwitchId)
                    |> Option.map(fun id -> Climate.number state.characteristics id "On" = Some 1.0)
                    |> Option.defaultValue true

                if not mainOn then
                    Some(acId, { pending with MainOnAt = None })
                else
                    let since = pending.MainOnAt |> Option.defaultValue now

                    let due =
                        now - since >= acBootDelay
                        && pending.LastSent
                           |> Option.forall(fun sent -> now - sent >= acRetryEvery)

                    if due then
                        sendAcQuietly state acId "Active" 1.0

                        Some(
                            acId,
                            {
                                pending with
                                    MainOnAt = Some since
                                    LastSent = Some now
                            }
                        )
                    else
                        Some(acId, { pending with MainOnAt = Some since }))
        |> Map.ofList

    { state with acPendingOn = pending }

let private toggleAcPower (state: PluginInnerState) (context: string) (layout: Climate.AcLayout) =
    let on = Climate.number state.characteristics layout.UniqueId "Active" = Some 1.0
    writeAc state context layout.UniqueId "Active" (if on then 0.0 else 1.0)

/// Changes the set temperature by whole degrees, within the AC's limits. Sent after a pause.
let private changeAcTemperature (state: PluginInnerState) (context: string) (layout: Climate.AcLayout) (delta: int) =
    let characteristic = Climate.targetCharacteristic state.characteristics layout
    let low, high = Climate.temperatureRange state.characteristics layout

    match Climate.number state.characteristics layout.UniqueId characteristic with
    | Some current ->
        let target = Math.Round(current + float delta) |> max low |> min high
        sendAcLater state context layout.UniqueId characteristic target

        {
            setAcLocal state layout.UniqueId characteristic target with
                acAdjusting =
                    state.acAdjusting
                    |> Map.add context (DateTime.Now + acAdjustHighlight)
        }
    | None ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

/// Sets a manual fan speed (leaving automatic fan speed if it was on).
let private setAcFanSpeed (state: PluginInnerState) (context: string) (layout: Climate.AcLayout) (level: float) =
    let state =
        match layout.FanId with
        | Some fanId when Climate.number state.characteristics fanId "TargetFanState" = Some 1.0 ->
            writeAc state context fanId "TargetFanState" 0.0
        | _ -> state

    writeAc state context layout.UniqueId "RotationSpeed" level

/// Fan key: next speed; after the top speed, automatic (when the AC has it), then the lowest.
let private cycleAcFan (state: PluginInnerState) (context: string) (layout: Climate.AcLayout) =
    let max = float(Climate.maxFanSpeed state.characteristics layout)
    let step = fanStep(int max)

    let isAuto =
        layout.FanId
        |> Option.exists(fun fanId -> Climate.number state.characteristics fanId "TargetFanState" = Some 1.0)

    let current =
        Climate.number state.characteristics layout.UniqueId "RotationSpeed"
        |> Option.defaultValue 0.0

    if isAuto then
        setAcFanSpeed state context layout step
    elif current + step > max + 0.01 then
        match layout.FanId with
        | Some fanId -> writeAc state context fanId "TargetFanState" 1.0
        | None -> setAcFanSpeed state context layout step
    else
        setAcFanSpeed state context layout (Math.Round(current / step) * step + step)

/// Dial turned while pressed: fan speed up or down. Past the top speed comes Auto (when
/// the AC has it); turning down from Auto goes back to the top speed.
let private turnAcFan (state: PluginInnerState) (context: string) (layout: Climate.AcLayout) (ticks: int) =
    let max = float(Climate.maxFanSpeed state.characteristics layout)
    let step = fanStep(int max)

    let isAuto =
        layout.FanId
        |> Option.exists(fun fanId -> Climate.number state.characteristics fanId "TargetFanState" = Some 1.0)

    let current =
        Climate.number state.characteristics layout.UniqueId "RotationSpeed"
        |> Option.defaultValue step

    match layout.FanId with
    | Some _ when isAuto && ticks > 0 -> state // already at the top: Auto
    | Some _ when isAuto -> setAcFanSpeed state context layout (max + float(ticks + 1) * step |> Operators.max step)
    | Some fanId when Math.Round(current / step) * step + float ticks * step > max + 0.01 ->
        writeAc state context fanId "TargetFanState" 1.0
    | _ ->
        let level =
            Math.Round(current / step) * step + float ticks * step
            |> min max
            |> Operators.max step

        setAcFanSpeed state context layout level

let private toggleAc (state: PluginInnerState) (context: string) (uniqueId: string) (characteristic: string) =
    let on = Climate.number state.characteristics uniqueId characteristic = Some 1.0
    writeAc state context uniqueId characteristic (if on then 0.0 else 1.0)

/// Mode button: turns that mode on. The other mode buttons are shown off straight away
/// (the plugin turns them off; the next poll confirms).
let private selectAcMode (state: PluginInnerState) (context: string) (layout: Climate.AcLayout) (switchId: string) =
    let name =
        layout.Switches
        |> List.tryFind(fun (id, _) -> id = switchId)
        |> Option.map snd

    match name with
    | Some name when Climate.isModeSwitch name ->
        let state = writeAc state context switchId "On" 1.0

        layout.Switches
        |> List.filter(fun (id, other) -> id <> switchId && Climate.isModeSwitch other)
        |> List.fold (fun state (id, _) -> setAcLocal state id "On" 0.0) state
    | Some _ -> toggleAc state context switchId "On"
    | None ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

/// Double tap: the next operating mode, in the profile's order (LG US-Q19KWZE3: Cool, Dry,
/// Viraat, Diet Cool, Fan). Viraat is the Jet switch; leaving it turns Jet off.
let private cycleAcMode (state: PluginInnerState) (context: string) (layout: Climate.AcLayout) =
    let key(name: string) =
        name.Trim().ToLower()

    let switchNamed name =
        layout.Switches
        |> List.tryFind(fun (_, switchName) -> key switchName = name)
        |> Option.map fst

    let order =
        match layout.Profile.ModeOrder with
        | [] -> [
            for _, name in layout.Switches do
                if Climate.isModeSwitch name then
                    key name
            if layout.JetId.IsSome then
                "jet"
          ]
        | order ->
            order
            |> List.filter(fun name ->
                if name = "jet" then
                    layout.JetId.IsSome
                else
                    (switchNamed name).IsSome)

    let isOn id =
        Climate.number state.characteristics id "On" = Some 1.0

    let jetOn = layout.JetId |> Option.exists isOn

    let current =
        if jetOn then
            "jet"
        else
            layout.Switches
            |> List.tryFind(fun (id, name) -> Climate.isModeSwitch name && isOn id)
            |> Option.map(snd >> key)
            |> Option.defaultValue "cool"

    match order with
    | [] -> state
    | _ ->
        let index = order |> List.tryFindIndex((=) current) |> Option.defaultValue -1

        match order[(index + 1) % order.Length], layout.JetId with
        | "jet", Some jetId -> writeAc state context jetId "On" 1.0
        | next, _ ->
            let state =
                match layout.JetId with
                | Some jetId when jetOn -> writeAc state context jetId "On" 0.0
                | _ -> state

            match switchNamed next with
            | Some switchId -> selectAcMode state context layout switchId
            | None -> state

/// Key press (also from a multi-action).
let private pressAcKey (state: PluginInnerState) (context: string) (settings: obj) =
    let setting =
        Domain.tryParse<Domain.ActionSetting> settings
        |> Option.defaultValue Domain.emptyActionSetting

    match acLayoutFor state setting with
    | Some _ when mainOff state setting -> turnMainOn state context setting
    | Some layout ->
        match setting.AcKey |> Option.defaultValue "power" with
        | "power" -> toggleAcPower state context layout
        | "temp_up" -> changeAcTemperature state context layout 1
        | "temp_down" -> changeAcTemperature state context layout -1
        | "fan" -> cycleAcFan state context layout
        | "swing" -> toggleAc state context layout.UniqueId "SwingMode"
        | "jet" ->
            match layout.JetId with
            | Some jetId -> toggleAc state context jetId "On"
            | None -> state
        | "light" ->
            match layout.LightId with
            | Some lightId -> toggleAc state context lightId "On"
            | None -> state
        | key when key.StartsWith "switch:" -> selectAcMode state context layout (key.Substring 7)
        | _ -> state
    | None ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

// Air purifier --------------------------------------------------------------------

let private purifierLayoutFor (state: PluginInnerState) (setting: Domain.ActionSetting) =
    setting.AccessoryId
    |> Option.bind(fun id -> Map.tryFind id state.purifierLayouts)

/// Purifier dial: the toggle picked with press and turn (index into purifierToggles), set on
/// release.
let private purifierToggleCursor =
    System.Collections.Generic.Dictionary<string, int>()

/// The purifier's toggles a press and turn steps through: Night mode, continuous monitoring.
let private purifierToggles(layout: Purifier.PurifierLayout) = [
    match layout.NightId with
    | Some id -> "Night mode", id
    | None -> ()
    match layout.MonitoringId with
    | Some id -> "Monitoring", id
    | None -> ()
]

let private purifierFor (state: PluginInnerState) (context: string) =
    state.purifierActions
    |> Map.tryFind context
    |> Option.bind(fun action -> purifierLayoutFor state action.Setting)

/// A purifier dial set to one page (Show: page:0 main, page:1 air, page:2 filter).
let private purifierFixedPage(setting: Domain.ActionSetting) =
    match setting.Control with
    | Some c when c.StartsWith "page:" ->
        match Int32.TryParse(c.Substring 5) with
        | true, page when page >= 0 && page < Purifier.pageCount -> Some page
        | _ -> None
    | _ -> None

let private purifierPage (state: PluginInnerState) (context: string) =
    match
        state.purifierActions
        |> Map.tryFind context
        |> Option.bind(fun a -> purifierFixedPage a.Setting)
    with
    | Some page -> page
    | None -> state.purifierPages |> Map.tryFind context |> Option.defaultValue 0

/// Purifier info keys: the reading shown first (Control "info:N": 0 air, 1 PM2.5, 2 PM10,
/// 3 filter).
let private purifierInfoStart(setting: Domain.ActionSetting) =
    match setting.Control with
    | Some c when c.StartsWith "info:" ->
        match Int32.TryParse(c.Substring 5) with
        | true, n -> n % 4
        | _ -> 0
    | _ -> 0

let private purifierModel
    (state: PluginInnerState)
    (context: string)
    (setting: Domain.ActionSetting)
    (isEncoder: bool)
    : obj =
    match purifierLayoutFor state setting with
    | None ->
        box {|
            kind = "power"
            title = "Purifier"
            message =
                if setting.AccessoryId.IsSome then
                    "Purifier not found"
                else
                    "Pick a purifier"
        |}
    | Some layout ->
        let view = Purifier.view state.characteristics layout

        // While a fan setting is being applied, show where it is going, not where it is.
        let auto, level =
            match state.purifierTargets |> Map.tryFind layout.UniqueId with
            | Some target -> target.Auto, (if target.Auto then view.Level else Some target.Level)
            | None -> view.Auto, view.Level

        let kind, lit, label =
            match setting.AcKey |> Option.defaultValue "power" with
            | "fan"
            | "fan_up"
            | "fan_down"
            | "info" as key -> key, false, ""
            | "auto" -> "toggle", auto, "Auto"
            | "night" -> "toggle", (view.Night = Some true), "Night"
            | "monitoring" -> "toggle", (view.Monitoring = Some true), "Monitor"
            | _ -> "power", view.IsOn, ""

        box {|
            kind = kind
            title =
                match setting.Label with
                | Some label when label.Trim() <> "" -> label
                | _ -> layout.Name
            on = view.IsOn
            lit = lit
            label = label
            auto = auto
            level = level
            top = view.Top
            night = view.Night
            monitoring = view.Monitoring
            // Press and turn: the toggles, the picked one lit.
            picker =
                match purifierToggleCursor.TryGetValue context with
                | true, cursor when isEncoder ->
                    purifierToggles layout
                    |> List.mapi(fun i (name, id) ->
                        box {|
                            name = name
                            on = SceneStatus.isOn state.characteristics (Some id) = Some true
                            picked = i = cursor
                        |})
                    |> Array.ofList
                | _ -> null
            rating = view.Rating
            ratingColor = view.RatingColor
            pm25 = view.Pm25.Text
            pm25Color = Readout.levelColor view.Pm25.Level
            pm10 = view.Pm10.Text
            pm10Color = Readout.levelColor view.Pm10.Level
            filter = view.FilterLife
            filterChange = view.FilterChange
            page = if isEncoder then purifierPage state context else 0
            pages = Purifier.pageCount
            info =
                state.purifierKeyInfo
                |> Map.tryFind context
                |> Option.defaultValue(purifierInfoStart setting)
            adjusting =
                state.acAdjusting
                |> Map.tryFind context
                |> Option.exists(fun until -> until > DateTime.Now)
            message = ""
        |}

/// Purifier strips: PM above this shows the air page by itself...
let private purifierPmHigh = 60.0
/// ...and below this, the main page again.
let private purifierPmClear = 30.0

/// Purifier strips showing the air page because PM is high ("shown"), or whose page was
/// changed by a tap while it was ("cancelled": left alone until PM is down again).
let private purifierAirAuto =
    System.Collections.Generic.Dictionary<string, string>()

/// Purifier strips: high PM brings up the air page, and the main page comes back once it is
/// down; a tap in between cancels that until PM is down again.
let private purifierAirWatch(state: PluginInnerState) =
    let pages =
        state.purifierActions
        |> Map.fold
            (fun (pages: Map<string, int>) context action ->
                match
                    (if action.IsEncoder && (purifierFixedPage action.Setting).IsNone then
                         purifierLayoutFor state action.Setting
                     else
                         None)
                    |> Option.bind(Purifier.pmHigh state.characteristics)
                with
                | None -> pages
                | Some pm ->
                    let page = pages |> Map.tryFind context |> Option.defaultValue 0

                    match purifierAirAuto.TryGetValue context with
                    | true, mode when pm < purifierPmClear ->
                        purifierAirAuto.Remove context |> ignore

                        if mode = "shown" && page = Purifier.airPage then
                            pages |> Map.add context 0
                        else
                            pages
                    | true, _ -> pages
                    | _ when pm > purifierPmHigh ->
                        purifierAirAuto[context] <- "shown"
                        pages |> Map.add context Purifier.airPage
                    | _ -> pages)
            state.purifierPages

    { state with purifierPages = pages }

/// Redraws each purifier dial and key whose image would change.
let renderPurifierActions(state: PluginInnerState) =
    let state = purifierAirWatch state

    let actions =
        state.purifierActions
        |> Map.map(fun context action ->
            let model = purifierModel state context action.Setting action.IsEncoder
            let signature = Purifier.signature model

            if signature = action.LastRendered then
                action
            else
                if action.IsEncoder then
                    state.replyAgent.Post
                    <| PluginCommand.SetFeedback(context, box {| canvas = Purifier.renderDial model |})
                else
                    let image: Dto.SetImagePayload = {
                        image = Purifier.renderKey model
                        target = None
                        state = None
                    }

                    state.replyAgent.Post <| PluginCommand.SetImage(context, image)

                { action with LastRendered = signature })

    { state with purifierActions = actions }

/// Fan changes are applied once the dial (or key) has been still this long (ms).
let private purifierSettle = 1000
/// Wait after each command before reading back and sending the next (ms). The Dyson drops
/// commands that come less than about a second apart.
let private purifierCommandGap = 1200
/// Commands per fan change before giving up with an alert. Auto to a manual speed normally
/// takes three (Auto switch, manual mode, speed); the rest are retries.
let private purifierMaxCommands = 6

/// Set by the agent: posts a Timer event for a context after a delay (ms).
let private scheduleTimer = ref(fun (_: string) (_: string) (_: int) -> ())

// Energy readings are fetched in the background so the agent never waits on the network
// (with many plugs, waiting froze every dial and key for seconds). Each answer lands here,
// keyed "helper url|query", and an "energy" Timer event redraws from it.
let private energyResults =
    System.Collections.Generic.Dictionary<string, Energy.Fetched * DateTime>()

let private energyInFlight = System.Collections.Generic.HashSet<string>()

/// When each read in energyInFlight started (the outage watch counts a slow one as no answer).
let private energyStarted =
    System.Collections.Generic.Dictionary<string, DateTime>()

// Sensors (Tapo hub): the helper's /sensors answer per helper URL, fetched the same way.
/// Sensors actions showing the motion panel (a tap switches).
let private sensorMotionPanel = System.Collections.Generic.HashSet<string>()

let private sensorResults =
    System.Collections.Generic.Dictionary<string, Result<Sensors.Sensor[], string> * DateTime>()

/// Energy actions pressed: they show "Refreshing…" until their fresh reads are back.
let private energyRefreshing = System.Collections.Generic.HashSet<string>()
let mutable private energyRedrawPending = false
let private postEnergyRedraw = ref(fun () -> ())

// TV Status: a "tvstatus" Timer event redraws when a /tv answer arrives.
let mutable private tvStatusRedrawPending = false
let private postTvStatusRedraw = ref(fun () -> ())

// TV Status dials: the pane shown (0 status, 1 inputs), the input picked with press-and-turn
// (index into TvStatus.switchable, and when the pick lapses), and an input just switched to
// (shown as current until the TV confirms, or the time passes).
let private tvsPages = System.Collections.Generic.Dictionary<string, int>()

let private tvsCursors =
    System.Collections.Generic.Dictionary<string, int * DateTime>()

let private tvsPending =
    System.Collections.Generic.Dictionary<string, string * DateTime>()

/// Why the last input switch failed, shown on the strip until the time passes.
let private tvsError =
    System.Collections.Generic.Dictionary<string, string * DateTime>()

// Release after press-and-turn: some setups (a dial in a Dial Stack) never send dialUp after a
// pressed turn. Dials that have sent one rely on it; the others switch once the turning has
// stopped for releaseFallbackMs. The latest pressed turn per dial, to tell which timer is current.
let private releaseSeen = System.Collections.Generic.HashSet<string>()
let private lastPressedTurn = System.Collections.Generic.Dictionary<string, int>()
let mutable private pressedTurnCounter = 0
let private releaseFallbackMs = 1500

let mutable private purifierVersion = 0

/// Where the fan is going: the pending target, else what the purifier reports.
let private purifierAim (state: PluginInnerState) (layout: Purifier.PurifierLayout) =
    match state.purifierTargets |> Map.tryFind layout.UniqueId with
    | Some target -> target.Auto, target.Level
    | None ->
        Purifier.isAuto state.characteristics layout,
        Purifier.level state.characteristics layout |> Option.defaultValue 1

/// Sets the fan target. Nothing is sent yet: once nothing has changed for purifierSettle,
/// the "pusync" Timer reads the purifier and sends one command at a time until it matches.
let private aimPurifier
    (state: PluginInnerState)
    (context: string)
    (layout: Purifier.PurifierLayout)
    (auto: bool)
    (level: int)
    =
    purifierVersion <- purifierVersion + 1
    let version = purifierVersion
    scheduleTimer.Value context $"pusync:{version}" purifierSettle

    {
        state with
            purifierTargets =
                state.purifierTargets
                |> Map.add layout.UniqueId {
                    Context = context
                    Auto = auto
                    Level = level
                    Version = version
                    Sent = 0
                }
            acAdjusting =
                state.acAdjusting
                |> Map.add context (DateTime.Now + acAdjustHighlight)
    }

/// Fan speed up or down. Past the top speed comes Auto; down from Auto is the top speed.
let private turnPurifierFan (state: PluginInnerState) (context: string) (layout: Purifier.PurifierLayout) (ticks: int) =
    let _, top = Purifier.speedStep state.characteristics layout
    let auto, level = purifierAim state layout

    if auto then
        if ticks < 0 then
            aimPurifier state context layout false (max 1 (top + 1 + ticks))
        else
            state
    elif level + ticks > top then
        aimPurifier state context layout true level
    else
        aimPurifier state context layout false (max 1 (level + ticks))

/// Fan key: 1, 2 ... top, Auto, 1 ...
let private cyclePurifierFan (state: PluginInnerState) (context: string) (layout: Purifier.PurifierLayout) =
    let _, top = Purifier.speedStep state.characteristics layout

    match purifierAim state layout with
    | true, _ -> aimPurifier state context layout false 1
    | false, level when level >= top -> aimPurifier state context layout true level
    | false, level -> aimPurifier state context layout false (level + 1)

/// Reads the given services straight from Homebridge (not waiting for the poll) into the cache.
let private readFresh (state: PluginInnerState) (ids: string list) =
    async {
        match state.client with
        | None -> return state
        | Some client ->
            let characteristics = ref state.characteristics

            for id in ids do
                match! client.GetAccessory id with
                | Ok accessory ->
                    for ch in accessory.serviceCharacteristics do
                        characteristics.Value <- characteristics.Value |> Map.add (id, ch.``type``) ch
                | Error e -> console.warn $"Purifier read failed: {e}"

            let idSet = set ids

            return {
                state with
                    characteristics = characteristics.Value
                    optimisticUntil =
                        state.optimisticUntil
                        |> Map.filter(fun (id, _) _ -> not(idSet.Contains id))
            }
    }

/// One step of applying a fan target: read the purifier, then done, give up, or send the
/// next command and come back after purifierCommandGap to check it.
let private syncPurifier (state: PluginInnerState) (context: string) (version: int) =
    async {
        match purifierFor state context with
        | Some layout ->
            match state.purifierTargets |> Map.tryFind layout.UniqueId with
            | Some target when target.Version = version ->
                let! state = readFresh state [ layout.UniqueId; yield! Option.toList layout.AutoId ]
                let finish = state.purifierTargets |> Map.remove layout.UniqueId

                match Purifier.nextCommand state.characteristics layout target.Auto target.Level with
                | None -> return { state with purifierTargets = finish }
                | Some(id, characteristic, _) when target.Sent >= purifierMaxCommands ->
                    let message =
                        $"Purifier: {layout.Name} did not reach the fan setting ({characteristic} still wrong after {target.Sent} commands)"

                    console.error message
                    state.replyAgent.Post <| PluginCommand.LogMessage message
                    state.replyAgent.Post <| PluginCommand.ShowAlert target.Context
                    return { state with purifierTargets = finish }
                | Some(id, characteristic, value) ->
                    sendAc state target.Context id characteristic value
                    scheduleTimer.Value context $"pusync:{version}" purifierCommandGap

                    return {
                        state with
                            purifierTargets =
                                state.purifierTargets
                                |> Map.add layout.UniqueId { target with Sent = target.Sent + 1 }
                    }
            | _ -> return state
        | None -> return state
    }

let private togglePurifierPower (state: PluginInnerState) (context: string) (layout: Purifier.PurifierLayout) =
    let on = Purifier.isOn state.characteristics layout
    writeAc state context layout.UniqueId "Active" (if on then 0.0 else 1.0)

let private setSwitch (state: PluginInnerState) (context: string) (id: string option) (on: bool) =
    match id with
    | Some id when
        Climate.number state.characteristics id "On"
        <> Some(if on then 1.0 else 0.0)
        ->
        writeAc state context id "On" (if on then 1.0 else 0.0)
    | _ -> state

let private toggleOptional (state: PluginInnerState) (context: string) (id: string option) =
    match id with
    | Some id -> toggleAc state context id "On"
    | None -> state

/// Key press (also from a multi-action). Fan keys do nothing while the purifier is off.
/// Purifier dial, released after press and turn: toggles the picked one (Night mode or
/// continuous monitoring).
let private pickPurifierToggle (state: PluginInnerState) (context: string) =
    match purifierToggleCursor.TryGetValue context with
    | true, cursor ->
        purifierToggleCursor.Remove context |> ignore

        match purifierFor state context with
        | Some layout ->
            match purifierToggles layout |> List.tryItem cursor with
            | Some(_, id) -> toggleOptional state context (Some id)
            | None -> state
        | None -> state
    | _ -> state

let private pressPurifierKey (state: PluginInnerState) (context: string) (settings: obj) =
    let setting =
        Domain.tryParse<Domain.ActionSetting> settings
        |> Option.defaultValue Domain.emptyActionSetting

    match purifierLayoutFor state setting with
    | Some layout ->
        let on = Purifier.isOn state.characteristics layout

        match setting.AcKey |> Option.defaultValue "power" with
        | "fan" when on -> cyclePurifierFan state context layout
        | "fan_up" when on -> turnPurifierFan state context layout 1
        | "fan_down" when on -> turnPurifierFan state context layout -1
        | "auto" when on ->
            let auto, level = purifierAim state layout
            aimPurifier state context layout (not auto) level
        | "night" -> toggleOptional state context layout.NightId
        | "monitoring" -> toggleOptional state context layout.MonitoringId
        | "info" ->
            let next =
                ((state.purifierKeyInfo
                  |> Map.tryFind context
                  |> Option.defaultValue(purifierInfoStart setting))
                 + 1) % 4

            {
                state with
                    purifierKeyInfo = state.purifierKeyInfo |> Map.add context next
            }
        | "power" -> togglePurifierPower state context layout
        | _ -> state
    | None ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

// Energy meter ------------------------------------------------------------------

/// Scene Status: the shared scene setup (in the global settings), if one has been made.
let private sharedScene(state: PluginInnerState) =
    state.globals
    |> Option.bind(fun g -> g.Scene)
    |> Option.filter(fun cfg -> cfg.Scenes.Length > 0)

/// Sensors panels: contexts showing the scene panel (the motion panel is sensorMotionPanel).
let private sensorScenePanel = System.Collections.Generic.HashSet<string>()

/// Sensors panels: contexts showing the power supply panel.
let private sensorSupplyPanel = System.Collections.Generic.HashSet<string>()

/// Sensors panels: contexts showing the climate page (temperature and humidity, even with a
/// door open), the tap after the doors while a door is open.
let private sensorClimatePanel = System.Collections.Generic.HashSet<string>()

/// Sensors actions with a picked door open now (the tap cycle offers the climate page then).
let private sensorDoorOpen = System.Collections.Generic.HashSet<string>()

/// The setup and tracking a Scene Status action, or a Sensors scene panel, uses: the shared
/// setup (one tracking for all), else the action's own (settings from 1.26.0.0).
let private sceneSource (state: PluginInnerState) (context: string) =
    match state.sceneActions |> Map.tryFind context with
    | Some action ->
        match sharedScene state with
        | Some cfg -> Some({ action.Setting with Scene = Some cfg }, "shared")
        | None -> Some(action.Setting, context)
    | None when state.energyActions.ContainsKey context ->
        sharedScene state
        |> Option.map(fun cfg ->
            {
                Domain.emptyActionSetting with
                    Scene = Some cfg
            },
            "shared")
    | None -> None

/// What a Scene Status action or Sensors scene panel shows now. Greyed out (offline) like
/// the readouts when Homebridge has not answered for 3 poll intervals.
/// The mains supply (the shared scene setup's Power switch): on or off, since when, and how
/// long the last outage lasted. Kept in the global settings, so a restart keeps "since".
let mutable private supplyOn: bool option = None
let mutable private supplySince = DateTime.MinValue
let mutable private supplyLastOutage = 0.0
let mutable private supplyDirty = false
let mutable private supplyStored: (bool * DateTime * float) option = None
/// "since" is a guess (started without a stored time for this state): not shared, and a time
/// another Stream Deck shares for the same state replaces it.
let mutable private supplyGuessed = false
/// The last cut's length is to come from the helper (this Stream Deck saw only part of it).
let mutable private supplyCutFromHelper = false

/// Short "how long": 45s, 12m, 3h 12m, 2d 4h.
let private shortDuration(seconds: float) =
    let s = int(max 0.0 seconds)

    if s < 60 then
        $"{s}s"
    elif s < 3600 then
        $"{s / 60}m"
    elif s < 86400 then
        let m = (s % 3600) / 60
        if m = 0 then $"{s / 3600}h" else $"{s / 3600}h {m}m"
    else
        let h = (s % 86400) / 3600
        if h = 0 then $"{s / 86400}d" else $"{s / 86400}d {h}h"

/// Notes the supply now: a change starts a new "since" (an outage that ends is remembered).
let private noteSupply(state: PluginInnerState) =
    match
        sharedScene state
        |> Option.bind(fun cfg -> SceneStatus.isOn state.characteristics cfg.SupplyId)
    with
    | Some on when supplyOn <> Some on ->
        let now = DateTime.Now

        match supplyOn, supplyStored with
        | None, Some(storedOn, since, last) ->
            // First reading after a start: the stored state goes on if it is the same.
            supplySince <- if storedOn = on then since else now
            supplyGuessed <- storedOn <> on
            supplyLastOutage <- last
        | None, None ->
            supplySince <- now
            supplyGuessed <- true
        | Some false, _ ->
            // A cut seen from its start is measured here; one this Stream Deck only saw part
            // of (it started during it) is left to the helper's, which knows its start.
            if not supplyGuessed then
                supplyLastOutage <- (now - supplySince).TotalSeconds
            else
                supplyCutFromHelper <- true

            supplySince <- now
            supplyGuessed <- false
        | Some _, _ ->
            supplySince <- now
            supplyGuessed <- false

        supplyOn <- Some on
        supplyDirty <- true
    | _ -> ()

/// What the supply panel draws.
let private supplyModel(state: PluginInnerState) : obj =
    noteSupply state
    let now = DateTime.Now

    box {|
        title = "Power"
        on =
            match supplyOn with
            | Some on -> box on
            | None -> null
        since =
            if supplySince = DateTime.MinValue then
                ""
            else
                shortDuration (now - supplySince).TotalSeconds
        lastOutage =
            if supplyLastOutage > 0.0 then
                shortDuration supplyLastOutage
            else
                ""
    |}

let private sceneView (state: PluginInnerState) (context: string) =
    sceneSource state context
    |> Option.map(fun (setting, key) ->
        let staleAfter = TimeSpan.FromSeconds(float(max 30 (3 * state.updateInterval)))
        let stale = DateTime.Now - state.lastSuccessfulUpdate > staleAfter

        SceneStatus.evaluate
            state.characteristics
            state.serviceNames
            setting
            (SceneStatus.tracking key)
            stale
            DateTime.Now)

/// Scene Controller actions (tracked with the Scene Status ones, in sceneActions).
let private sceneControllers = System.Collections.Generic.HashSet<string>()

/// Scene Controllers picking a scene: the index picked, shown until then.
let private scenePicks =
    System.Collections.Generic.Dictionary<string, int * DateTime>()

/// Dynamic Scene Controller keys: each press restarts the wait before the pick is set.
let mutable private scenePickVersion = 0

/// What a Scene Controller key sets this long after its last press (Dynamic).
let private scenePickKeyMs = 2000

/// Scene Controller dials (Dynamic): press and turn picks; the pick is set when this
/// countdown ends, and every move starts it again.
let private scenePickDialSeconds = 3

/// Scene Controller dials: when the countdown ends.
let private scenePickDeadline =
    System.Collections.Generic.Dictionary<string, DateTime>()

/// Movie Mode buttons: when the key or dial went down (a long press turns it on).
let private moviePressedAt =
    System.Collections.Generic.Dictionary<string, DateTime>()

/// Movie Mode buttons: a first press, waiting for the second (turning it on needs two).
let private moviePrimedUntil =
    System.Collections.Generic.Dictionary<string, DateTime>()

/// Turning Movie Mode on: a second press within this, or a press held this long.
let private movieConfirmMs = 1500.0
let private movieHoldMs = 500.0

/// Scene Controllers that have just set a scene: shown as set for a moment (index, until).
let private sceneConfirmed =
    System.Collections.Generic.Dictionary<string, int * DateTime>()

let private sceneControlOf(action: TrackedAction) =
    match action.Setting.Control with
    | Some c when c.Trim() <> "" -> c
    | _ -> "dynamic"

/// The scene a Scene Controller is picking, if it is.
let private scenePick(context: string) =
    match scenePicks.TryGetValue context with
    | true, (index, until) when until > DateTime.Now -> Some index
    | true, _ ->
        scenePicks.Remove context |> ignore
        None
    | _ -> None

/// What a Scene Controller button shows: a control (one thing), the scene being picked, or
/// (Dynamic, not picking) None: the scene status, as on Scene Status.
let private sceneControlModel (state: PluginInnerState) (context: string) (action: TrackedAction) =
    let control = sceneControlOf action

    match sharedScene state, sceneView state context with
    | Some cfg, Some view ->
        let confirmed =
            match sceneConfirmed.TryGetValue context with
            | true, (index, until) when until > DateTime.Now -> Some index
            | true, _ ->
                sceneConfirmed.Remove context |> ignore
                None
            | _ -> None

        match control, scenePick context with
        | "dynamic", _ when confirmed.IsSome ->
            Some(SceneStatus.pickModel state.characteristics state.serviceNames cfg confirmed.Value "Setting ✓")
        | "dynamic", Some index ->
            let hint =
                match scenePickDeadline.TryGetValue context with
                | true, deadline when action.IsEncoder ->
                    let left = max 1 (int(ceil (deadline - DateTime.Now).TotalSeconds))
                    $"Sets in {left} s · turn to change"
                | _ when action.IsEncoder -> "Press and turn to pick"
                | _ -> "Sets in 2 s"

            Some(SceneStatus.pickModel state.characteristics state.serviceNames cfg index hint)
        | "dynamic", None -> None
        | _ ->
            let model =
                SceneStatus.controlModel state.characteristics state.serviceNames cfg view action.Setting.Label control

            match moviePrimedUntil.TryGetValue context with
            | true, until when control = "movie" && not model.active && until > DateTime.Now ->
                Some { model with hint = "Again to turn on" }
            | _ -> Some model
    | _ when control = "dynamic" -> None
    | _, Some view ->
        Some(
            SceneStatus.controlModel
                state.characteristics
                state.serviceNames
                Domain.emptySceneConfig
                view
                action.Setting.Label
                control
        )
    | _ -> None

/// Table light: the setup last handed to the helper, and when.
let mutable private tablePosted = ""
let mutable private tableTried = ""
let mutable private tableTriedAt = DateTime.MinValue
let mutable private tablePosting = false

/// Hands the table light setup to the helper, which watches the switches and sets the light
/// by itself (with or without Stream Deck): sent when it changes, and every 10 minutes.
let private tablePush (state: PluginInnerState) (cfg: Domain.SceneConfig) =
    let refOf(id: string) =
        match state.serviceBridges |> Map.tryFind id, serviceIids.TryGetValue id with
        | Some(bridge, aid), (true, iid) -> Some(bridge, aid, iid)
        | _ -> None

    let refJson(bridge: string, aid: int, iid: int) =
        box {|
            bridge = bridge
            aid = aid
            iid = iid
        |}

    let optRef(id: string option) =
        match id with
        | Some id -> refOf id |> Option.map refJson |> Option.toObj
        | None -> null

    let setup =
        match cfg.TableLightId with
        | Some light when light <> "" ->
            let ids = [
                yield! cfg.Scenes |> Array.map(fun s -> s.Id)
                yield!
                    [ cfg.SetId; cfg.ExecutingId; cfg.SupplyId; cfg.AlbumLightId ]
                    |> List.choose id
                yield! cfg.TableNeedOn |> Option.defaultValue [||]
                yield! cfg.TableNeedOff |> Option.defaultValue [||]
            ]

            // Only once Homebridge has told where every switch is.
            if ids |> List.forall(fun id -> (refOf id).IsSome) then
                Some(
                    JS.JSON.stringify(
                        box {|
                            light = light
                            scenes =
                                cfg.Scenes
                                |> Array.map(fun s ->
                                    box {|
                                        look = s.Id
                                        name = SceneStatus.sceneName state.characteristics state.serviceNames cfg s
                                        ``ref`` = refJson (refOf s.Id).Value
                                    |})
                            set = optRef cfg.SetId
                            executing = optRef cfg.ExecutingId
                            supply = optRef cfg.SupplyId
                            album = optRef cfg.AlbumLightId
                            needOn =
                                cfg.TableNeedOn
                                |> Option.defaultValue [||]
                                |> Array.map(fun id -> refJson (refOf id).Value)
                            needOff =
                                cfg.TableNeedOff
                                |> Option.defaultValue [||]
                                |> Array.map(fun id -> refJson (refOf id).Value)
                        |}
                    )
                )
            else
                None
        | _ -> Some "{}"

    // "Off" only when the light was taken out here: another Stream Deck (another Mac, its own
    // settings) without a table light must not clear the setup this one gave the helper.
    let setup =
        match setup with
        | Some "{}" when tablePosted = "" || tablePosted = "{}" -> None
        | other -> other

    match setup with
    // A change at once; the same setup again every 10 minutes (the helper may have restarted
    // without its file), or after a minute when sending it failed.
    | Some text when
        not tablePosting
        && (text <> tableTried
            || DateTime.Now - tableTriedAt > TimeSpan.FromMinutes(if tableTried = tablePosted then 10.0 else 1.0))
        ->
        let url = Domain.helperBase state.globals Domain.emptyActionSetting

        if url <> "" then
            tablePosting <- true
            tableTried <- text
            tableTriedAt <- DateTime.Now

            async {
                let! error = SceneStatus.postAuto url text
                tablePosting <- false

                if error = "" then
                    if text <> tablePosted then
                        state.replyAgent.Post
                        <| PluginCommand.LogMessage(
                            if text = "{}" then
                                "Table light: off"
                            else
                                "Table light: setup handed to the helper"
                        )

                    tablePosted <- text
                else
                    tablePosted <- ""
            }
            |> Async.StartImmediate
    | _ -> ()

/// Redraws each Scene Status dial and key whose image would change. The shared setup is
/// evaluated on every poll, shown or not, so its timers (how long the lock has been on) hold.
let renderSceneStatus(state: PluginInnerState) =
    match sharedScene state with
    | Some cfg ->
        tablePush state cfg

        SceneStatus.evaluate
            state.characteristics
            state.serviceNames
            {
                Domain.emptyActionSetting with
                    Scene = Some cfg
            }
            (SceneStatus.tracking "shared")
            false
            DateTime.Now
        |> ignore
    | None -> ()

    let actions =
        state.sceneActions
        |> Map.map(fun context action ->
            match
                (if sceneControllers.Contains context then
                     sceneControlModel state context action
                 else
                     None)
            with
            | Some model ->
                let signature = SceneStatus.controlSignature model

                if signature = action.LastRendered then
                    action
                else
                    if action.IsEncoder then
                        state.replyAgent.Post
                        <| PluginCommand.SetFeedback(
                            context,
                            box {|
                                canvas = SceneStatus.renderControlDial model
                            |}
                        )
                    else
                        let image: Dto.SetImagePayload = {
                            image = SceneStatus.renderControlKey model
                            target = None
                            state = None
                        }

                        state.replyAgent.Post <| PluginCommand.SetImage(context, image)

                    { action with LastRendered = signature }
            | None ->
                match sceneView state context with
                | None -> action
                | Some view ->
                    let signature = SceneStatus.signature view

                    if signature = action.LastRendered then
                        action
                    else
                        if action.IsEncoder then
                            state.replyAgent.Post
                            <| PluginCommand.SetFeedback(
                                context,
                                box {|
                                    canvas = SceneStatus.renderDial view
                                |}
                            )
                        else
                            let image: Dto.SetImagePayload = {
                                image = SceneStatus.renderKey view
                                target = None
                                state = None
                            }

                            state.replyAgent.Post <| PluginCommand.SetImage(context, image)

                        { action with LastRendered = signature })

    { state with sceneActions = actions }

/// Attempts at clearing the lock and "scene is set" before a retry gives up.
let private sceneClearAttempts = 3
/// Wait after each clearing write before reading back (ms).
let private sceneClearGap = 1500

let private sceneLog (state: PluginInnerState) (message: string) =
    console.warn message
    state.replyAgent.Post <| PluginCommand.LogMessage message

/// Whether a press would retry: the scene shown has failed.
let private sceneFailed (state: PluginInnerState) (context: string) =
    sceneView state context |> Option.exists SceneStatus.canRetry

/// A tap on a Scene Status key or strip (or a press on a Sensors scene panel): after a
/// failure, turns the lock and "scene is set" off, then (sceneRetryStep) fires the trigger.
/// Otherwise only the alert.
let private retryScene (state: PluginInnerState) (context: string) =
    match sceneSource state context, sceneView state context with
    | Some(setting, key), Some view ->
        let cfg = SceneStatus.config setting
        let track = SceneStatus.tracking key

        if not(SceneStatus.canRetry view) || cfg.TriggerId.IsNone then
            if SceneStatus.canRetry view then
                sceneLog state "Scene Status: pick the trigger switch to retry from the Stream Deck"

            state.replyAgent.Post <| PluginCommand.ShowAlert context
            state
        else
            track.Clearing <- true
            track.RetryFailedUntil <- DateTime.MinValue
            track.LockSince <- None
            track.MismatchSince <- None
            let state = setSwitch state context cfg.ExecutingId false
            let state = setSwitch state context cfg.SetId false
            scheduleTimer.Value context "scretry:1" sceneClearGap
            state
    | _ -> state

/// One step of a retry: reads the lock and "scene is set" back; once both are off, fires the
/// trigger. Writes them again if not, and gives up after sceneClearAttempts.
let private sceneRetryStep (state: PluginInnerState) (context: string) (attempt: int) =
    async {
        match sceneSource state context with
        | Some(setting, key) when (SceneStatus.tracking key).Clearing ->
            let cfg = SceneStatus.config setting
            let track = SceneStatus.tracking key
            let ids = List.choose id [ cfg.ExecutingId; cfg.SetId ]
            let! state = readFresh state ids

            let isOff(id: string option) =
                id
                |> Option.forall(fun id -> Climate.number state.characteristics id "On" <> Some 1.0)

            if isOff cfg.ExecutingId && isOff cfg.SetId then
                track.Clearing <- false
                track.RetryUntil <- DateTime.Now + SceneStatus.retryWindow
                track.LockSince <- None
                track.MismatchSince <- None

                match cfg.TriggerId with
                | Some trigger -> return writeAc state context trigger "On" 1.0
                | None -> return state
            elif attempt >= sceneClearAttempts then
                track.Clearing <- false
                track.RetryFailedUntil <- DateTime.Now + SceneStatus.retryFailedShown
                sceneLog state "Scene Status: retry gave up, the lock or the scene-set switch did not turn off"
                state.replyAgent.Post <| PluginCommand.ShowAlert context
                return state
            else
                let state = setSwitch state context cfg.ExecutingId false
                let state = setSwitch state context cfg.SetId false
                scheduleTimer.Value context $"scretry:{attempt + 1}" sceneClearGap
                return state
        | _ -> return state
    }

/// Scene Controller: turns a scene's switch on (the scene logic takes it from there).
let private setScene (state: PluginInnerState) (context: string) (id: string) =
    // Already the scene: nothing to do (the key's own drawing says so; no overlay).
    if Climate.number state.characteristics id "On" = Some 1.0 then
        state
    else
        writeAc state context id "On" 1.0

/// Scene Controller reset: the lock and "scene is set" off (no trigger), so the next scene
/// set starts clean.
let private resetScene (state: PluginInnerState) (context: string) =
    match sharedScene state with
    | Some cfg ->
        let track = SceneStatus.tracking "shared"
        track.Clearing <- false
        track.RetryUntil <- DateTime.MinValue
        track.RetryFailedUntil <- DateTime.MinValue
        track.LockSince <- None
        track.MismatchSince <- None
        let state = setSwitch state context cfg.ExecutingId false
        setSwitch state context cfg.SetId false
    | None ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

/// Reset the current scene, as the Home app's reset scenes do: with Sleep on (bedtime), the delay
/// on; otherwise Scene is set off; then the trigger on, which runs the scene logic again.
let private resetCurrentScene (state: PluginInnerState) (context: string) (cfg: Domain.SceneConfig) =
    let sleeping = SceneStatus.isOn state.characteristics cfg.SleepId = Some true

    let state =
        if sleeping then
            setSwitch state context cfg.DelayId true
        else
            setSwitch state context cfg.SetId false

    match cfg.TriggerId with
    | Some id -> writeAc state context id "On" 1.0
    | None -> state

/// Scene Controller: what one button does when pressed or tapped (not Dynamic).
let private sceneControlPress (state: PluginInnerState) (context: string) =
    match state.sceneActions |> Map.tryFind context, sharedScene state with
    | Some action, Some cfg ->
        match sceneControlOf action with
        | c when c.StartsWith "scene:" -> setScene state context (c.Substring 6)
        | "movie" ->
            // Off: any press. On: for safety, a second press soon after, or a long press.
            let id = cfg.Movie |> Option.map(fun m -> m.Id)
            let now = DateTime.Now

            let held =
                match moviePressedAt.TryGetValue context with
                | true, at -> (now - at).TotalMilliseconds >= movieHoldMs
                | _ -> false

            moviePressedAt.Remove context |> ignore

            let primed =
                match moviePrimedUntil.TryGetValue context with
                | true, until -> until > now
                | _ -> false

            if
                SceneStatus.isOn state.characteristics id = Some true
                || held
                || primed
            then
                moviePrimedUntil.Remove context |> ignore
                toggleOptional state context id
            else
                moviePrimedUntil[context] <- now.AddMilliseconds movieConfirmMs
                scheduleTimer.Value context "scmovie" (int movieConfirmMs + 100)
                state
        | "bedroom" -> toggleOptional state context cfg.BedroomOffId
        | "album" -> toggleOptional state context cfg.AlbumLightId
        | "reset" -> resetScene state context
        | _ -> state
    | _ ->
        state.replyAgent.Post <| PluginCommand.ShowAlert context
        state

/// Scene Controller (Dynamic): moves the pick by steps, starting from the scene that is on.
let private moveScenePick (state: PluginInnerState) (context: string) (steps: int) (forMs: int) =
    match sharedScene state with
    | Some cfg ->
        let count = (SceneStatus.pickItemsFor state.characteristics cfg).Length

        let start =
            match scenePick context with
            | Some index -> index
            | None ->
                SceneStatus.currentIndex state.characteristics cfg
                |> Option.defaultValue(if steps > 0 then -1 else 0)

        let index = ((start + steps) % count + count) % count
        scenePicks[context] <- (index, DateTime.Now.AddMilliseconds(float forMs))
    | None -> ()

/// Scene Controller (Dynamic): sets the scene being picked, if any, and shows it as set for
/// a moment.
let private setScenePick (state: PluginInnerState) (context: string) =
    scenePickDeadline.Remove context |> ignore

    match scenePick context, sharedScene state with
    | Some index, Some cfg ->
        let items = SceneStatus.pickItemsFor state.characteristics cfg
        let index = index % items.Length
        scenePicks.Remove context |> ignore

        let confirm() =
            sceneConfirmed[context] <- (index, DateTime.Now.AddSeconds 2.0)
            scheduleTimer.Value context "scconfirm" 2100

        match items[index] with
        | "bedroom" ->
            confirm()
            toggleOptional state context cfg.BedroomOffId
        | "album" ->
            confirm()
            toggleOptional state context cfg.AlbumLightId
        | "resetscene" ->
            confirm()
            resetCurrentScene state context cfg
        | "resetlogic" ->
            // As the Home app's Reset Scene Logic: the trigger, the lock and scene set off.
            confirm()
            let state = setSwitch state context cfg.TriggerId false
            resetScene state context
        | item when Climate.number state.characteristics (item.Substring 6) "On" = Some 1.0 ->
            // Already the scene: no command, straight back to the scene status (SET).
            state
        | item ->
            confirm()
            setScene state context (item.Substring 6)
    | _ -> state

/// Draws an energy action's model on its dial strip or key.
let private postEnergy (state: PluginInnerState) (context: string) (isEncoder: bool) (model: obj) =
    if isEncoder then
        state.replyAgent.Post
        <| PluginCommand.SetFeedback(context, box {| canvas = Energy.renderDial model |})
    else
        let image: Dto.SetImagePayload = {
            image = Energy.renderKey model
            target = None
            state = None
        }

        state.replyAgent.Post <| PluginCommand.SetImage(context, image)

/// Reads each energy action's plug through the helper and redraws what changed.
/// fresh: actions just pressed, whose plug the helper reads now rather than from its cache.
/// Sensors: a panel shown for a while because something happened on it (motion, a door
/// opening, the scene changing or failing), then back to the panel the taps picked.
let private sensorAutoPanel =
    System.Collections.Generic.Dictionary<string, string * DateTime>()

/// What each Sensors action last saw on each panel, to spot what changed ("motion", "door",
/// "scene" per context).
let private sensorLastSeen =
    System.Collections.Generic.Dictionary<string * string, string>()

let private sensorAutoSeconds = 30.0

/// Sensors buttons set to one panel (Show: main, motion or scene), not Dynamic.
let private sensorFixed = System.Collections.Generic.Dictionary<string, string>()

/// "start:scene" (the Smart Panel scene dial beside a temperature shown elsewhere): starts on
/// the scene page, taps still cycle the pages. Applied when it changes.
let private sensorStart = System.Collections.Generic.Dictionary<string, string>()

let private sensorNoteFixed (context: string) (setting: Domain.ActionSetting) =
    match setting.Control with
    | Some("main" | "motion" | "scene" | "doors" | "supply" | "humidity" as panel) -> sensorFixed[context] <- panel
    | _ -> sensorFixed.Remove context |> ignore

    let start = setting.Control |> Option.defaultValue ""

    let before =
        match sensorStart.TryGetValue context with
        | true, s -> s
        | _ -> ""

    if start.StartsWith "start:" && start <> before then
        sensorClimatePanel.Remove context |> ignore
        sensorMotionPanel.Remove context |> ignore
        sensorSupplyPanel.Remove context |> ignore
        sensorScenePanel.Remove context |> ignore

        if start = "start:scene" then
            sensorScenePanel.Add context |> ignore
    elif not(start.StartsWith "start:") && before.StartsWith "start:" then
        // Back to the sensor status.
        sensorClimatePanel.Remove context |> ignore
        sensorScenePanel.Remove context |> ignore
        sensorMotionPanel.Remove context |> ignore
        sensorSupplyPanel.Remove context |> ignore

    sensorStart[context] <- start

/// The panel a Sensors action picked with taps: "main", "motion" or "scene" (or its Show).
let private sensorChosenPanel(context: string) =
    match sensorFixed.TryGetValue context with
    | true, panel -> panel
    | _ when sensorSupplyPanel.Contains context -> "supply"
    | _ when sensorScenePanel.Contains context -> "scene"
    | _ when sensorMotionPanel.Contains context -> "motion"
    | _ when sensorClimatePanel.Contains context -> "climate"
    | _ -> "main"

/// The panel a Sensors action shows now: one with news, for a while, else the picked one.
let private sensorPanel(context: string) =
    match sensorAutoPanel.TryGetValue context with
    | _ when sensorFixed.ContainsKey context -> sensorFixed[context]
    | true, (panel, until) when until > DateTime.Now -> panel
    | true, _ ->
        sensorAutoPanel.Remove context |> ignore
        sensorChosenPanel context
    | _ -> sensorChosenPanel context

/// Notes what a Sensors action sees on one panel; when it changed (not the first look) and
/// changed: true, shows that panel for a while unless it is the picked one.
let private sensorNews
    (context: string)
    (panel: string)
    (kind: string)
    (seen: string)
    (news: string -> string -> bool)
    =
    match sensorLastSeen.TryGetValue((context, kind)) with
    | true, before when before <> seen ->
        sensorLastSeen[(context, kind)] <- seen

        if
            news before seen
            && not(sensorFixed.ContainsKey context)
            && sensorChosenPanel context <> panel
        then
            sensorAutoPanel[context] <- (panel, DateTime.Now.AddSeconds sensorAutoSeconds)
    | true, _ -> ()
    | _ -> sensorLastSeen[(context, kind)] <- seen

/// Looks for news for a Sensors action: motion starting (or a later last motion), a door
/// opening, the scene switches changing or the scene failing.
let private sensorWatch
    (state: PluginInnerState)
    (context: string)
    (picked: Domain.PlugRef[])
    (sensors: Sensors.Sensor[] option)
    =
    match sensors with
    | Some sensors ->
        let ids = picked |> Array.map(fun p -> p.Id) |> set
        let mine = sensors |> Array.filter(fun s -> ids.Contains s.Id && s.Online)

        // Motion: the sensors detecting now, and the latest last motion.
        let motions = mine |> Array.filter(fun s -> s.Kind = "motion")

        // A dial resting on its scene page (the Smart Panel's scene dial) leaves motion and door
        // news to another Sensors dial on the strip, so it shows once.
        let otherSensorsDial =
            sensorChosenPanel context = "scene"
            && state.energyActions
               |> Map.exists(fun c a ->
                   c <> context
                   && a.IsEncoder
                   && a.Setting.SensorList.IsSome
                   && sensorChosenPanel c <> "scene")

        if motions.Length > 0 then
            let active =
                motions
                |> Array.filter(fun s -> s.Motion = Some true)
                |> Array.map(fun s -> s.Id)
                |> Array.sort

            let latest = motions |> Array.choose(fun s -> s.LastMotion) |> Array.fold max 0.0

            let seen = String.Join(",", active) + "|" + string(int latest)

            sensorNews context "motion" "motion" seen (fun before now ->
                let activeOf(text: string) =
                    (text.Split '|').[0].Split ',' |> Array.filter(fun a -> a <> "")

                let latestOf(text: string) =
                    match Double.TryParse((text.Split '|').[1]) with
                    | true, v -> v
                    | _ -> 0.0

                let wasActive = activeOf before |> set

                not otherSensorsDial
                && ((activeOf now |> Array.exists(fun a -> not(wasActive.Contains a)))
                    || latestOf now > latestOf before))

        // Doors: the ones open.
        let doors = mine |> Array.filter(fun s -> s.Kind = "contact")

        if doors.Length > 0 then
            let opened =
                doors
                |> Array.filter(fun s -> s.Open = Some true)
                |> Array.map(fun s -> s.Id)
                |> Array.sort

            // The climate page is offered only while a door is open (it shows the climate
            // then); with the doors shut the main page shows the climate already.
            if opened.Length > 0 && mine |> Array.exists(fun s -> s.Kind = "climate") then
                sensorDoorOpen.Add context |> ignore
            else
                sensorDoorOpen.Remove context |> ignore

            sensorNews context "main" "door" (String.Join(",", opened)) (fun before now ->
                let was = before.Split ',' |> set

                not otherSensorsDial
                && now.Split ',' |> Array.exists(fun d -> d <> "" && not(was.Contains d)))
    | None -> ()

    // Scene: any switch of the shared setup (scenes, Movie Mode, scene is set, executing,
    // trigger, power, bedroom, album glow) changing.
    match sharedScene state with
    | Some cfg ->
        let ids = [
            yield! cfg.Scenes |> Array.map(fun s -> s.Id)
            yield! cfg.Movie |> Option.map(fun m -> m.Id) |> Option.toList
            yield!
                [
                    cfg.SetId
                    cfg.ExecutingId
                    cfg.TriggerId
                    cfg.SupplyId
                    cfg.BedroomOffId
                    cfg.SleepId
                    cfg.WakeId
                    cfg.WfhId
                    cfg.MonitorId
                    cfg.DayId
                    cfg.NightId
                    cfg.AlbumLightId
                ]
                |> List.choose id
        ]

        let seen =
            ids
            |> List.map(fun id ->
                match Climate.number state.characteristics id "On" with
                | Some v -> $"{id}={v}"
                | None -> $"{id}=?")
            |> String.concat ","

        // A failure counts too (the lock held too long changes no switch); Auto On (a lock or a
        // switch) as the screen shows it.
        let failed = if sceneFailed state context then "|fail" else ""
        let autoOn = "|auto:" + SceneStatus.autoOnOf state.characteristics cfg
        // No scene popup while a scene dial already shows it on the dial strip (a Scene Status
        // or Scene Controller dial, a Smart Panel's included).
        let sceneDialShown =
            state.sceneActions
            |> Map.exists(fun c a -> c <> context && a.IsEncoder)
            // (or a Sensors dial resting on its scene page: the Smart Panel's scene dial)
            || state.energyActions
               |> Map.exists(fun c a ->
                   c <> context
                   && a.IsEncoder
                   && a.Setting.SensorList.IsSome
                   && sensorChosenPanel c = "scene")

        sensorNews context "scene" "scene" (seen + failed + autoOn) (fun _ _ -> not sceneDialShown)
    | None -> ()

let renderEnergyWith (fresh: Set<string>) (state: PluginInnerState) =
    async {
        let actions = ref state.energyActions

        for context, action in Map.toList state.energyActions do
            let setting = action.Setting

            let label = setting.Label |> Option.filter(fun label -> label.Trim() <> "")

            let title =
                match label, setting.PowerDeviceName, setting.AccessoryId with
                | Some label, _, _ -> label
                | None, _, _ when setting.SensorList.IsSome -> "Sensors"
                | None, Some name, _ when setting.PowerDevice.IsSome -> name
                | None, _, Some id -> state.serviceNames |> Map.tryFind id |> Option.defaultValue "Energy"
                | _ -> "Energy"

            let message text =
                box {|
                    title = title
                    readings = [||]
                    message = text
                |}

            let url = Domain.helperBase state.globals setting

            // The latest answer for a plug, never waiting: a stale one (or a pressed action's)
            // is fetched again in the background, and its arrival redraws. One fetch per plug at
            // a time, shared by every action showing that plug.
            let keys = ResizeArray<string>()

            let fetch(query: string) =
                async {
                    let key = $"{url}|{query}"
                    keys.Add key

                    let cached =
                        match energyResults.TryGetValue key with
                        | true, value -> Some value
                        | _ -> None

                    let maxAge = max 1.0 (float state.updateInterval - 0.5)

                    let stale =
                        fresh.Contains context
                        || cached
                           |> Option.forall(fun (_, at) -> (DateTime.Now - at).TotalSeconds >= maxAge)

                    if stale && not(energyInFlight.Contains key) then
                        energyInFlight.Add key |> ignore
                        energyStarted[key] <- DateTime.Now

                        let query = if fresh.Contains context then query + "&fresh=1" else query

                        async {
                            let! result = Energy.fetchPower url query
                            energyResults[key] <- (result, DateTime.Now)
                            energyInFlight.Remove key |> ignore
                            postEnergyRedraw.Value()
                        }
                        |> Async.StartImmediate

                    return cached |> Option.map fst
                }

            let chosen = setting.EnergyReadings |> Option.defaultValue Energy.readingKeys

            // Switched off: values greyed out, except watts or amps above zero (power still
            // flowing), which are red. Volts stay grey: an off plug still sees the mains.
            let readingsOf (values: Map<string, float * bool>) (off: bool) =
                Energy.readingKeys
                |> Array.filter(fun k -> Array.contains k chosen)
                |> Array.choose(fun k ->
                    values
                    |> Map.tryFind k
                    |> Option.map(fun (value, computed) ->
                        let alert = off && (k = "W" || k = "A") && value > 0.0

                        box {|
                            key = k
                            text = Energy.format k value
                            unit = k
                            computed = computed
                            dim = off && not alert
                            alert = alert
                        |}))

            let shown (title: string) (readings: obj[]) (off: bool) (note: string) =
                box {|
                    title = title
                    readings = readings
                    message =
                        if readings.Length > 0 then ""
                        elif off then "Off"
                        else "Not reported"
                    off = off
                    note = note
                |}

            let! model =
                match setting.SensorList, setting.PowerDeviceList with
                | Some picked, _ ->
                    // Sensors: the picked Tapo hub sensors, one /sensors read for all of them.
                    async {
                        sensorNoteFixed context setting

                        let key = $"sensors|{url}"
                        keys.Add key

                        let cached =
                            match sensorResults.TryGetValue key with
                            | true, value -> Some value
                            | _ -> None

                        let maxAge = max 1.0 (float state.updateInterval - 0.5)

                        let stale =
                            fresh.Contains context
                            || cached
                               |> Option.forall(fun (_, at) -> (DateTime.Now - at).TotalSeconds >= maxAge)

                        if stale && url <> "" && not(energyInFlight.Contains key) then
                            energyInFlight.Add key |> ignore
                            energyStarted[key] <- DateTime.Now
                            let wantFresh = fresh.Contains context

                            async {
                                let! result = Sensors.fetch url wantFresh
                                sensorResults[key] <- (result, DateTime.Now)
                                energyInFlight.Remove key |> ignore
                                postEnergyRedraw.Value()
                            }
                            |> Async.StartImmediate

                        let fetched =
                            if url = "" then
                                Some(Error "Set the helper URL")
                            else
                                cached |> Option.map fst

                        sensorWatch
                            state
                            context
                            picked
                            (match fetched with
                             | Some(Ok sensors) -> Some sensors
                             | _ -> None)

                        return
                            Sensors.model
                                (match sensorPanel context with
                                 | "motion" -> "motion"
                                 | "doors" -> "doors"
                                 | "climate" -> "climate"
                                 | "humidity" -> "humidity"
                                 | _ -> "main")
                                title
                                picked
                                (setting.SensorNames |> Option.defaultValue [||])
                                (if action.IsEncoder then 3 else 2)
                                DateTime.Now
                                fetched
                    }
                | None, Some plugs when plugs.Length > 0 ->
                    // Energy Total: the listed plugs added up.
                    async {
                        let title = label |> Option.defaultValue "Total"
                        let results = ResizeArray()

                        for plug in plugs do
                            match! fetch("device=" + Uri.EscapeDataString plug.Id) with
                            | Some result -> results.Add result
                            | None -> () // not answered yet

                        let powers =
                            results
                            |> Seq.choose (function
                                | Energy.Readings p -> Some p
                                | _ -> None)
                            |> List.ofSeq

                        let firstError =
                            results
                            |> Seq.tryPick (function
                                | Energy.HelperOffline e -> Some e
                                | _ -> None)

                        if powers.IsEmpty then
                            return
                                box {|
                                    title = title
                                    readings = [||]
                                    message =
                                        if results.Count = 0 then
                                            "Loading…"
                                        else
                                            firstError |> Option.defaultValue "No power readings"
                                |}
                        else
                            // Off only when every plug that answered is off.
                            let off = powers |> List.forall(fun p -> p.On = Some false)

                            let note =
                                if powers.Length = plugs.Length then
                                    $"{plugs.Length} plugs"
                                else
                                    $"{powers.Length} of {plugs.Length} plugs"

                            return shown title (readingsOf (Energy.total powers) off) off note
                    }
                | None, Some _ -> async { return message "Add plugs" }
                | None, None ->
                    // A plug the helper reads itself, else (settings from before 1.15) a Homebridge accessory.
                    let query =
                        match setting.PowerDevice with
                        | Some device -> Some("device=" + Uri.EscapeDataString device)
                        | None ->
                            setting.AccessoryId
                            |> Option.bind(fun id -> state.serviceBridges.TryFind id)
                            |> Option.map(fun (bridge, aid) -> $"bridge={Uri.EscapeDataString bridge}&aid={aid}")

                    match query with
                    | None ->
                        async {
                            return
                                message(
                                    if setting.AccessoryId.IsSome then
                                        "Plug not found"
                                    else
                                        "Pick a plug"
                                )
                        }
                    | Some query ->
                        async {
                            match! fetch query with
                            | None -> return message "Loading…"
                            | Some(Energy.HelperOffline error) -> return message error
                            | Some Energy.NoReadings -> return message "No power readings"
                            | Some(Energy.Readings power) ->
                                let off = power.On = Some false

                                // The helper's current name for the plug, unless the action has a label.
                                let title =
                                    match label, power.Name with
                                    | None, Some name -> name
                                    | _ -> title

                                return shown title (readingsOf (Energy.complete power) off) off ""
                        }

            // A pressed action shows "Refreshing…" until its fresh reads are back.
            let model =
                if energyRefreshing.Contains context then
                    if keys |> Seq.exists energyInFlight.Contains then
                        message "Refreshing…"
                    else
                        energyRefreshing.Remove context |> ignore
                        model
                else
                    model

            let isSensors = setting.SensorList.IsSome

            // Sensors: the supply panel draws the mains supply.
            let supply =
                if isSensors && sensorPanel context = "supply" then
                    Some(supplyModel state)
                else
                    None

            // Sensors: the scene panel draws the shared scene setup instead.
            let scene =
                if isSensors && sensorPanel context = "scene" then
                    sceneView state context
                else
                    None

            let signature =
                match supply, scene with
                | Some m, _ -> "supply" + Sensors.signature m
                | _, Some view -> "scene" + SceneStatus.signature view
                | _ when isSensors -> Sensors.signature model
                | _ -> Energy.signature model

            if signature <> action.LastRendered then
                if action.IsEncoder then
                    let canvas =
                        match supply, scene with
                        | Some m, _ -> Sensors.renderSupplyDial m
                        | _, Some view -> SceneStatus.renderDial view
                        | _ when isSensors -> Sensors.renderDial model
                        | _ -> Energy.renderDial model

                    state.replyAgent.Post
                    <| PluginCommand.SetFeedback(context, box {| canvas = canvas |})
                else
                    let image: Dto.SetImagePayload = {
                        image =
                            (match supply, scene with
                             | Some m, _ -> Sensors.renderSupplyKey m
                             | _, Some view -> SceneStatus.renderKey view
                             | _ when isSensors -> Sensors.renderKey model
                             | _ -> Energy.renderKey model)
                        target = None
                        state = None
                    }

                    state.replyAgent.Post <| PluginCommand.SetImage(context, image)

                actions.Value <-
                    actions.Value
                    |> Map.add context { action with LastRendered = signature }

        return {
            state with
                energyActions = actions.Value
        }
    }

let renderEnergy(state: PluginInnerState) =
    renderEnergyWith Set.empty state

/// A press or tap on an energy action: shows "Refreshing…" at once, then reads that plug
/// fresh from the helper (not its cache) and redraws, even if nothing changed.
let refreshEnergy (state: PluginInnerState) (context: string) =
    async {
        match state.energyActions |> Map.tryFind context with
        | None -> return state
        | Some action ->
            let setting = action.Setting

            // Sensors keep their picture until the fresh read is back: no interim message.
            let state =
                if setting.SensorList.IsSome then
                    state
                else
                    let title =
                        [
                            setting.Label
                            if setting.PowerDeviceList.IsNone then
                                setting.PowerDeviceName
                        ]
                        |> List.choose id
                        |> List.tryFind(fun t -> t.Trim() <> "")
                        |> Option.defaultValue(if setting.PowerDeviceList.IsSome then "Total" else "Energy")

                    box {|
                        title = title
                        readings = [||]
                        message = "Refreshing…"
                    |}
                    |> postEnergy state context action.IsEncoder

                    energyRefreshing.Add context |> ignore

                    {
                        state with
                            energyActions =
                                state.energyActions
                                |> Map.add context { action with LastRendered = "" }
                    }

            return! renderEnergyWith (Set.singleton context) state
    }

/// Draws each TV Status action from the latest /tv answer, fetching a new one in the
/// background when it is stale (or forced: a press). Never waits on the network.
/// The page a TV Status dial shows (keys always show the status).
/// When a dial's volume was last turned on the Status page: the Volume screen shows for a moment.
let private tvsVolumeFlash =
    System.Collections.Generic.Dictionary<string, DateTime>()

/// The TV volume a turn has just set (sound on the TV speakers), shown until the helper has it.
let private tvsTvVolume =
    System.Collections.Generic.Dictionary<string, float * DateTime>()

/// TV Status dials: when each was last touched (tap, press, turn).
let private tvsLastTouched =
    System.Collections.Generic.Dictionary<string, DateTime>()

/// TV Status dials: what the Status page last showed (power, input, picture mode, badges).
let private tvsHomeSeen = System.Collections.Generic.Dictionary<string, string>()

/// A TV Status dial goes back to the Status page on a change only if untouched this long.
let private tvsHomeIdle = TimeSpan.FromSeconds 10.0

let private tvsTouched(context: string) =
    tvsLastTouched[context] <- DateTime.Now

/// What the Status page shows of a TV, as a string that changes when it does.
let private tvsHomeKey(tv: TvStatus.Tv) =
    String.Join(
        "|",
        [|
            string tv.On
            string tv.ScreenOff
            tv.Input |> Option.defaultValue ""
            tv.PictureMode |> Option.defaultValue ""
            tv.DynamicRange |> Option.defaultValue ""
            string tv.GameOptimizer
            tv.ToneMapping |> Option.defaultValue ""
        |]
    )

/// Back to the Status page when what it shows changes and the dial has been left alone for
/// tvsHomeIdle. A change while it is in use leaves the page as it is.
let private tvsWatchHome (context: string) (tv: TvStatus.Tv option) =
    match tv with
    | Some tv ->
        let key = tvsHomeKey tv

        let idle =
            match tvsLastTouched.TryGetValue context with
            | true, at -> DateTime.Now - at >= tvsHomeIdle
            | _ -> true

        match tvsHomeSeen.TryGetValue context with
        | true, before when before <> key && idle && not(tvsCursors.ContainsKey context) ->
            tvsPages.Remove context |> ignore
        | _ -> ()

        tvsHomeSeen[context] <- key
    | None -> ()

let private tvsPageName (action: TrackedAction) (context: string) =
    let pages =
        TvStatus.pages action.Setting.AccessoryId.IsSome action.Setting.StatusVolumeId.IsSome

    match tvsPages.TryGetValue context with
    // Set to one page (Show).
    | _ when
        action.IsEncoder
        && action.Setting.Control
           |> Option.exists(fun c -> Array.contains c pages)
        ->
        action.Setting.Control.Value
    | true, index when action.IsEncoder -> pages[index % pages.Length]
    | _ -> "status"


/// The Apple TV is on its screensaver, when it reports a screensaver app. (Apple TV
/// Enhanced's "Screensaver" switch is a remote key that starts it, not its state.)
let private screenSaverOn (_: PluginInnerState) (tv: TvStatus.Tv) =
    match tv.AtvAppId with
    | Some id ->
        let id = id.ToLower()

        id.Contains "screensaver"
        || id.Contains "idlescreen"
        || id.Contains "aerial"
    | None -> false

/// The TV with "Screen Saver" as the Apple TV's app while its screensaver runs.
let private withScreenSaver (state: PluginInnerState) (tv: TvStatus.Tv) =
    if screenSaverOn state tv then
        {
            tv with
                AtvApp = Some "Screen Saver"
                AtvAppId = None
        }
    else
        tv

let renderTvStatusWith (force: bool) (state: PluginInnerState) =
    let mutable actions = state.tvStatusActions

    for context, action in Map.toList state.tvStatusActions do
        let setting = action.Setting
        let url = Domain.helperBase state.globals setting

        let cached =
            match tvStatusResults.TryGetValue url with
            | true, value -> Some value
            | _ -> None

        let maxAge = max 1.0 (float state.updateInterval - 0.5)

        let stale =
            force
            || cached
               |> Option.forall(fun (_, at) -> (DateTime.Now - at).TotalSeconds >= maxAge)

        if url <> "" && stale && not(tvStatusInFlight.Contains url) then
            tvStatusInFlight.Add url |> ignore

            async {
                let! result = TvStatus.fetch url
                tvStatusResults[url] <- (result, DateTime.Now)
                tvStatusInFlight.Remove url |> ignore
                postTvStatusRedraw.Value()
            }
            |> Async.StartImmediate

        let title =
            setting.Label
            |> Option.filter(fun l -> l.Trim() <> "")
            |> Option.defaultValue ""

        let fetched =
            match tvsError.TryGetValue context with
            | true, (text, until) when until > DateTime.Now -> Some(Error text)
            | true, _ ->
                tvsError.Remove context |> ignore

                if url = "" then
                    Some(Error "Set the helper URL")
                else
                    cached |> Option.map fst
            | _ ->
                if url = "" then
                    Some(Error "Set the helper URL")
                else
                    cached |> Option.map fst

        // The Apple TV on its screensaver: "Screen Saver" as its app.
        let fetched = fetched |> Option.map(Result.map(Array.map(withScreenSaver state)))

        let tv =
            match fetched with
            | Some(Ok tvs) -> TvStatus.pick tvs setting.StatusTv
            | _ -> None

        if action.IsEncoder then
            tvsWatchHome context tv

        // A switched-to input stays shown until the TV reports it, or 8 s pass.
        let pending =
            match tvsPending.TryGetValue context with
            | true, (id, until) when
                until > DateTime.Now
                && tv |> Option.forall(fun tv -> tv.Input <> Some id)
                ->
                Some id
            | true, _ ->
                tvsPending.Remove context |> ignore
                None
            | _ -> None

        let cursor =
            match tvsCursors.TryGetValue context with
            | true, (index, until) when until > DateTime.Now -> Some index
            | true, _ ->
                tvsCursors.Remove context |> ignore
                None
            | _ -> None

        // A turn on the Status page shows the Volume screen for a moment, then the Status page again.
        let page =
            match tvsPageName action context with
            | "status" when
                (match tvsVolumeFlash.TryGetValue context with
                 | true, until -> until > DateTime.Now
                 | _ -> false)
                ->
                "volume"
            | page -> page

        // Brightness from the Homebridge accessory picked for it (the TV's backlight bulb).
        let brightness =
            setting.AccessoryId
            |> Option.bind(fun id -> Climate.number state.characteristics id "Brightness")

        // Volume from the Homebridge fan picked for it (RotationSpeed, as Now Playing uses);
        // the TV's own while the sound is on its speakers (eARC off).
        noteVolumeFan setting.StatusVolumeId

        let volume =
            match tv with
            | Some tv when setting.StatusVolumeId.IsSome && TvStatus.onTvSpeakers tv ->
                match tvsTvVolume.TryGetValue context with
                | true, (v, until) when until > DateTime.Now -> Some v
                | _ -> tv.Volume
            | _ ->
                setting.StatusVolumeId
                |> Option.bind(fun id -> Climate.number state.characteristics id "RotationSpeed")

        let model =
            TvStatus.model
                title
                setting.StatusInputNames
                setting.StatusInputOrder
                setting.StatusInputsHidden
                fetched
                setting.StatusTv
                page
                cursor
                pending
                brightness
                volume
                url
                setting.StatusAtvInput

        let signature = TvStatus.signature model

        if signature <> action.LastRendered then
            if action.IsEncoder then
                state.replyAgent.Post
                <| PluginCommand.SetFeedback(context, box {| canvas = TvStatus.renderDial model |})
            else
                let image: Dto.SetImagePayload = {
                    image = TvStatus.renderKey model
                    target = None
                    state = None
                }

                state.replyAgent.Post <| PluginCommand.SetImage(context, image)

            actions <- actions |> Map.add context { action with LastRendered = signature }

    { state with tvStatusActions = actions }

let renderTvStatus = renderTvStatusWith false

// Washer ---------------------------------------------------------------------
// homebridge-samsung-washer-local: its status JSON per URL, read in the background like the TV
// status; a "washer" Timer event redraws when one arrives. Drain/Spin, pause, resume and start go
// through the washer's Homebridge switches (the washer plugin checks Remote Control).

let private washerResults =
    System.Collections.Generic.Dictionary<string, Result<Washer.Status, string> * DateTime>()

let private washerInFlight = System.Collections.Generic.HashSet<string>()
let mutable private washerRedrawPending = false
let private postWasherRedraw = ref(fun () -> ())

/// Panels pressed once: the command a second press before then sends.
let private washerPrimed =
    System.Collections.Generic.Dictionary<string, Washer.Command * DateTime>()

/// When each washer key went down (a hold offers the command, a short press turns the page).
let private washerDownAt = System.Collections.Generic.Dictionary<string, DateTime>()
let private washerHold = TimeSpan.FromMilliseconds 600.0

let private washerOffer(context: string) =
    match washerPrimed.TryGetValue context with
    | true, (command, until) when until > DateTime.Now -> Some command
    | _ -> None

/// The page each washer panel shows (0 cycle, 1 maintenance, 2 energy), and the phase it was
/// picked in: a change of phase (ending, done) brings the cycle page back.
let private washerPages =
    System.Collections.Generic.Dictionary<string, int * string>()

let private washerPage (context: string) (phase: string) =
    match washerPages.TryGetValue context with
    | true, (page, seen) when seen = phase -> page
    | true, _ ->
        washerPages.Remove context |> ignore
        0
    | _ -> 0

/// A line shown instead of the hint for a while (sent, failed, can't): text, tone, until.
let mutable private washerNote = ("", "", DateTime.MinValue)

/// The command sent and until when the washer should show it (then "didn't ...").
let mutable private washerSent: (Washer.Command * DateTime) option = None

let private washerUrl (state: PluginInnerState) (setting: Domain.ActionSetting) =
    let host = state.globals |> Option.map(fun g -> g.Host) |> Option.defaultValue ""

    Washer.statusUrl host setting.WasherUrl

/// Reads the washer again when the last answer is older than the poll interval (or force).
let private washerRefresh (state: PluginInnerState) (url: string) (force: bool) =
    let maxAge = max 3.0 (float state.updateInterval - 0.5)

    let stale =
        force
        || match washerResults.TryGetValue url with
           | true, (_, at) -> (DateTime.Now - at).TotalSeconds >= maxAge
           | _ -> true

    if url <> "" && stale && not(washerInFlight.Contains url) then
        washerInFlight.Add url |> ignore

        async {
            let! result = Washer.fetch url
            washerResults[url] <- (result, DateTime.Now)
            washerInFlight.Remove url |> ignore
            postWasherRedraw.Value()
        }
        |> Async.StartImmediate

let private washerStatus(url: string) =
    match washerResults.TryGetValue url with
    | true, (result, _) -> Some result
    | _ -> None

/// The bottom line: what a press does now, or why it can't.
let private washerHint (context: string) (isDial: bool) (status: Washer.Status option) =
    let now = DateTime.Now
    let phase = status |> Option.map Washer.phase |> Option.defaultValue ""

    match washerSent, status with
    | Some(command, _), Some s when Washer.achieved command s ->
        washerSent <- None
        washerNote <- ("", "", DateTime.MinValue)
    | Some(command, until), _ when now > until ->
        let failed =
            match command with
            | Washer.Command.Pause -> "Didn't pause"
            | Washer.Command.Resume -> "Didn't resume"
            | Washer.Command.Start -> "Didn't start"
            | Washer.Command.Drain -> "Drain/Spin didn't start"

        washerSent <- None
        washerNote <- (failed, "warn", now.AddSeconds 10.0)
        scheduleTimer.Value "" "washer" 10100
    | _ -> ()

    let note, tone, until = washerNote
    let press = if isDial then "Press" else "Hold"

    if until > now then
        note, tone
    else
        match status, washerOffer context with
        | Some s, Some command -> $"Press again: {Washer.commandText command s}", "accent"
        | _ ->
            match status, phase with
            | _, "ending" -> "Drain/Spin once it's done", "grey"
            | Some s, ("done" | "paused") when not s.RemoteControl -> "Smart Control is off", "warn"
            | Some s, ("done" | "paused") when not s.AllowWrites -> "Commands off in Homebridge", "grey"
            | Some _, "done" -> $"{press}: start Drain/Spin", "accent"
            | Some _, "paused" -> $"{press}: resume", "accent"
            | _ -> "", ""

let renderWasherWith (force: bool) (state: PluginInnerState) =
    let mutable actions = state.washerActions

    for context, action in Map.toList state.washerActions do
        let url = washerUrl state action.Setting
        washerRefresh state url force
        let status = washerStatus url

        let fetched =
            if url = "" then
                Some(Error "Set the Homebridge host")
            else
                status

        let ok =
            match fetched with
            | Some(Ok s) when s.Connected -> Some s
            | _ -> None

        let hint, tone = washerHint context action.IsEncoder ok

        let title =
            action.Setting.Label
            |> Option.filter(fun l -> l.Trim() <> "")
            |> Option.defaultValue ""

        let phase = ok |> Option.map Washer.phase |> Option.defaultValue ""
        let model = Washer.model title fetched hint tone (washerPage context phase)
        let signature = Washer.signature model

        if signature <> action.LastRendered then
            if action.IsEncoder then
                state.replyAgent.Post
                <| PluginCommand.SetFeedback(context, box {| canvas = Washer.renderDial model |})
            else
                let image: Dto.SetImagePayload = {
                    image = Washer.renderKey model
                    target = None
                    state = None
                }

                state.replyAgent.Post <| PluginCommand.SetImage(context, image)

            actions <- actions |> Map.add context { action with LastRendered = signature }

    { state with washerActions = actions }

let renderWasher = renderWasherWith false

/// A tap on the strip or a key press: the next page (cycle, maintenance, energy).
let private nextWasherPage (state: PluginInnerState) (context: string) =
    match state.washerActions |> Map.tryFind context with
    | None -> state
    | Some action ->
        let phase =
            match washerStatus(washerUrl state action.Setting) with
            | Some(Ok s) when s.Connected -> Washer.phase s
            | _ -> ""

        let page = (washerPage context phase + 1) % Washer.pageCount

        if page = 0 then
            washerPages.Remove context |> ignore
        else
            washerPages[context] <- (page, phase)

        washerPrimed.Remove context |> ignore
        renderWasher state

/// A dial press (or a held key). The first press offers what the washer's state allows (pause,
/// resume, start the selected course, Drain/Spin), a second within 5 s sends exactly that. On
/// another page it goes back to the cycle page.
let private pressWasher (state: PluginInnerState) (context: string) =
    if washerPages.ContainsKey context then
        washerPages.Remove context |> ignore
        renderWasher state
    else
        let now = DateTime.Now

        match state.washerActions |> Map.tryFind context with
        | None -> state
        | Some action ->
            let url = washerUrl state action.Setting

            // Only a recent answer: "On" resumes a paused cycle but starts one when idle.
            let status =
                match washerResults.TryGetValue url with
                | true, (Ok s, at) when s.Connected && (now - at).TotalSeconds < 20.0 -> Some s
                | _ -> None

            let say text tone seconds =
                washerNote <- (text, tone, now.AddSeconds seconds)
                scheduleTimer.Value "" "washer" (int(seconds * 1000.0) + 100)

            let offered = washerOffer context
            washerPrimed.Remove context |> ignore

            match
                status
                |> Option.bind(fun s -> Washer.command s |> Option.map(fun c -> s, c))
            with
            | None -> renderWasherWith true state
            | Some _ when washerSent.IsSome -> renderWasherWith true state
            | Some(s, command) ->
                if not s.RemoteControl then
                    say "Smart Control is off" "warn" 5.0
                elif not s.AllowWrites then
                    say "Commands off in Homebridge" "warn" 5.0
                elif offered <> Some command then
                    washerNote <- ("", "", DateTime.MinValue)
                    washerPrimed[context] <- (command, now.AddSeconds 5.0)
                    scheduleTimer.Value "" "washer" 5100
                else
                    let wanted, value, sending =
                        match command with
                        | Washer.Command.Pause -> s.RunningService, 0.0, "Pausing…"
                        | Washer.Command.Resume -> s.RunningService, 1.0, "Resuming…"
                        | Washer.Command.Start -> s.RunningService, 1.0, "Starting…"
                        | Washer.Command.Drain ->
                            Some(s.DrainService |> Option.defaultValue "Drain/Spin"), 1.0, "Starting Drain/Spin…"

                    let isDrain = command = Washer.Command.Drain

                    let switchId =
                        state.serviceNames
                        |> Map.tryFindKey(fun id name ->
                            (Some name = wanted || (isDrain && name.EndsWith "Drain/Spin"))
                            && state.characteristics.ContainsKey((id, "On")))

                    match switchId with
                    | Some id ->
                        sendAc state context id "On" value

                        state.replyAgent.Post
                        <| PluginCommand.LogMessage $"Washer: {Washer.commandText command s} sent"

                        washerSent <- Some(command, now.AddSeconds 30.0)
                        say sending "accent" 30.0
                        scheduleTimer.Value "" "washerread" 6000
                        scheduleTimer.Value "" "washerread" 15000
                    | None -> say "No washer switch in Homebridge" "warn" 6.0

                renderWasher state

/// A key: a short press turns the page; a hold offers the command and the next press sends it.
let private releaseWasherKey (state: PluginInnerState) (context: string) =
    let held =
        match washerDownAt.TryGetValue context with
        | true, at -> DateTime.Now - at >= washerHold
        | _ -> false

    washerDownAt.Remove context |> ignore

    if held then
        washerPages.Remove context |> ignore

    if held || (washerOffer context).IsSome then
        pressWasher state context
    else
        nextWasherPage state context

/// TV Status Brightness / Volume page: a turn sets the accessory's characteristic directly, as the Adjust dial
/// does (sent without waiting, the value held for optimisticWindow), and every dial showing it
/// is redrawn at once.
let private turnTvLevel
    (accessoryOf: Domain.ActionSetting -> string option)
    (characteristic: string)
    (state: PluginInnerState)
    (context: string)
    (ticks: int)
    =
    match state.tvStatusActions |> Map.tryFind context with
    | Some action ->
        match accessoryOf action.Setting with
        | Some id ->
            let key = id, characteristic

            match state.characteristics |> Map.tryFind key with
            | Some ch ->
                let current =
                    Climate.number state.characteristics id characteristic
                    |> Option.defaultValue 0.0

                let step = ch.minStep |> Option.map float |> Option.defaultValue 1.0

                let target =
                    current + float ticks * step
                    |> min(ch.maxValue |> Option.map float |> Option.defaultValue 100.0)
                    |> max(ch.minValue |> Option.map float |> Option.defaultValue 0.0)
                    |> int

                match state.client with
                | Some client ->
                    async {
                        match! client.SetAccessoryCharacteristic id characteristic target with
                        | Ok _ -> ()
                        | Error e -> console.error($"TV {characteristic} error: {e}")
                    }
                    |> Async.StartImmediate
                | None -> ()

                // Adjust dials on the same bulb follow at once.
                let dials =
                    state.dials
                    |> Map.map(fun dialContext dial ->
                        if
                            dial.Setting.AccessoryId = Some id
                            && dial.Setting.CharacteristicType = Some characteristic
                        then
                            state.replyAgent.Post
                            <| PluginCommand.SetFeedback(dialContext, adjustFeedback ch target)

                            {
                                dial with
                                    LastRendered = string target
                            }
                        else
                            dial)

                let updated = {
                    state with
                        characteristics =
                            state.characteristics
                            |> Map.add key { ch with value = Some(box target) }
                        optimisticUntil = state.optimisticUntil |> Map.add key (DateTime.Now + optimisticWindow)
                        dials = dials
                }

                // Now Playing strips showing the same fan follow at once.
                let updated =
                    if characteristic = "RotationSpeed" then
                        showFanVolume updated id target
                    else
                        updated

                renderTvStatus updated
            | None -> state
        | None -> state
    | None -> state

let private turnTvBrightness =
    turnTvLevel (fun setting -> setting.AccessoryId) "Brightness"

let private turnTvVolume =
    turnTvLevel (fun setting -> setting.StatusVolumeId) "RotationSpeed"

/// The TV a TV Status action shows, from the last /tv answer.
let private tvStatusTv (state: PluginInnerState) (context: string) =
    state.tvStatusActions
    |> Map.tryFind context
    |> Option.bind(fun action ->
        let url = Domain.helperBase state.globals action.Setting

        match tvStatusResults.TryGetValue url with
        | true, (Ok tvs, _) ->
            TvStatus.pick tvs action.Setting.StatusTv
            |> Option.map(fun tv -> action, url, tv)
        | _ -> None)

/// A volume turn on TV Status: the TV's own volume while the sound is on its speakers (eARC
/// off), through the helper; otherwise the picked fan's.
let private turnTvSound (state: PluginInnerState) (context: string) (ticks: int) =
    match tvStatusTv state context with
    | Some(_, url, tv) when TvStatus.onTvSpeakers tv ->
        let current =
            match tvsTvVolume.TryGetValue context with
            | true, (v, until) when until > DateTime.Now -> Some v
            | _ -> tv.Volume

        match current with
        | Some current ->
            let target = current + float ticks |> min 100.0 |> max 0.0
            tvsTvVolume[context] <- (target, DateTime.Now + TimeSpan.FromSeconds 4.0)

            async {
                let! error = TvStatus.setVolume(url, tv.Id, int target) |> Async.AwaitPromise

                if error <> "" then
                    console.error($"TV volume error: {error}")
            }
            |> Async.StartImmediate

            renderTvStatus state
        | None -> state
    | _ -> turnTvVolume state context ticks

/// TV Status press-and-turn: moves the pick through the inputs, starting at the current one.
let private moveTvsCursor (state: PluginInnerState) (context: string) (ticks: int) =
    match tvStatusTv state context with
    | Some(action, _, tv) when tv.On ->
        let inputs =
            TvStatus.switchable action.Setting.StatusInputOrder action.Setting.StatusInputsHidden tv

        if inputs.Length > 0 then
            let from =
                match tvsCursors.TryGetValue context with
                | true, (index, until) when until > DateTime.Now && index < inputs.Length -> index
                | _ ->
                    inputs
                    |> Array.tryFindIndex(fun i -> tv.Input = Some i.Id)
                    |> Option.defaultValue(if ticks > 0 then -1 else inputs.Length)

            let index = ((from + ticks) % inputs.Length + inputs.Length) % inputs.Length
            tvsCursors[context] <- (index, DateTime.Now + cursorTimeout)
    | _ -> ()

    renderTvStatus state

/// TV Status release: switches the TV to the picked input (through the helper).
let private switchTvsInput (state: PluginInnerState) (context: string) =
    match tvsCursors.TryGetValue context with
    | true, (index, until) when until > DateTime.Now ->
        tvsCursors.Remove context |> ignore

        match tvStatusTv state context with
        | Some(action, url, tv) ->
            let inputs =
                TvStatus.switchable action.Setting.StatusInputOrder action.Setting.StatusInputsHidden tv

            if index < inputs.Length then
                let input = inputs[index]
                tvsPending[context] <- (input.Id, DateTime.Now + TimeSpan.FromSeconds 8.0)

                async {
                    let! error = TvStatus.switchInput(url, tv.Id, input.Id) |> Async.AwaitPromise

                    if error <> "" then
                        // Shown on the strip for 4 s (then the status comes back).
                        console.warn("TV input switch failed", error)
                        tvsPending.Remove context |> ignore
                        tvsError[context] <- (error, DateTime.Now.AddSeconds 4.0)

                    postTvStatusRedraw.Value()
                }
                |> Async.StartImmediate
        | None -> ()
    | _ -> tvsCursors.Remove context |> ignore

    renderTvStatus state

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

        let! state =
            {
                state with
                    visibleActions = visibleActions
            }
            |> applyPendingInputs
            |> applyAcPending
            |> renderReadouts
            |> renderDials
            |> renderTvActions
            |> renderAcActions
            |> renderPurifierActions
            |> renderSceneStatus
            |> renderNowPlaying

        let! state = renderEnergy state
        return state |> renderTvStatus |> renderWasher
    }

let private forceRefresh(state: PluginInnerState) = {
    state with
        lastCharacteristicUpdate = DateTime.MinValue
}


// Smart Panel ----------------------------------------------------------------
// A Smart Panel shows one of the other actions at a time, picked by what matters now. It
// borrows that action's setup and its drawing, polling and controls: Stream Deck events for
// the panel are passed on as the action's own, and switching what it shows is a made-up
// WillDisappear (the old action) and WillAppear (the new one). Nothing is polled for it
// beyond light background checks of what is off screen.

[<Import("renderKey", "../SmartPanelCanvas.js")>]
let private smartPlaceholderKey(title: string, text: string) : string = jsNative

[<Import("renderDial", "../SmartPanelCanvas.js")>]
let private smartPlaceholderDial(title: string, text: string) : string = jsNative

[<Emit("Object.assign({}, $0, $1)")>]
let private assignObj (a: obj) (b: obj) : obj = jsNative

[<Emit("JSON.stringify($0)")>]
let private toJson(o: obj) : string = jsNative

[<Emit("(function (t) { try { var v = JSON.parse(t); return v && typeof v === 'object' ? v : {}; } catch (e) { return {}; } })($0)")>]
let private parseJsonObj(text: string) : obj = jsNative

[<Emit("Object.keys($0 || {})")>]
let private keysOf(o: obj) : string[] = jsNative

[<Emit("(($0 || {})[$1])")>]
let private getProp (o: obj) (key: string) : obj = jsNative

[<Emit("$0[$1] = $2")>]
let private setProp (o: obj) (key: string) (value: obj) : unit = jsNative

[<Emit("({})")>]
let private emptyObj() : obj = jsNative

[<Emit("(typeof ($0 || {}).Supply === 'string' ? $0.Supply : '')")>]
let private supplyText(globals: obj) : string = jsNative

[<Emit("(typeof ($0 || {}).SmartOrder === 'string' ? $0.SmartOrder : '')")>]
let private smartOrderText(globals: obj) : string = jsNative

/// Where each thing first showed, per layout and panel kind ("layout|d|kind" → slot): it
/// goes back there each time, so the panels keep their order.
let private smartOrder = System.Collections.Generic.Dictionary<string, int>()

/// When a Smart Panel last appeared or went: the order is remembered only once the page has
/// settled (5 s), not while its panels are still appearing.
let mutable private smartPanelsChangedAt = DateTime.MinValue

[<Emit("(typeof ($0 || {}).SmartSources === 'string' ? $0.SmartSources : '')")>]
let private smartSourcesText(globals: obj) : string = jsNative

[<Emit("(typeof ($0 || {}).state === 'string' ? $0.state : '')")>]
let private npStateOf(info: obj) : string = jsNative

/// The playing app, as "appId|name" (lower case).
[<Emit("(String(($0 || {}).appId || '') + '|' + String(($0 || {}).app || '')).toLowerCase()")>]
let private npAppOf(info: obj) : string = jsNative

/// One Smart Panel on screen, and what it shows ("" for nothing yet).
type SmartPanelInfo(context: string, device: string, isEncoder: bool, coordinates: Dto.Coordinates option) =
    member _.Context = context
    member _.Device = device
    member _.IsEncoder = isEncoder
    member _.Coordinates = coordinates
    member val Slot = 1 with get, set
    member val Idle = "auto" with get, set
    member val Current = "" with get, set
    member val Action = "" with get, set
    member val Settings: obj = null with get, set
    member val TouchedAt = DateTime.MinValue with get, set
    member val Placeholder = "" with get, set

let private smartPanels =
    System.Collections.Generic.Dictionary<string, SmartPanelInfo>()

/// The setups Smart Panels borrow, by "kind:Controller": the action and its settings.
let private smartSources =
    System.Collections.Generic.Dictionary<string, string * obj>()

/// Setups seen on screen this session (they win over what the global settings hold).
let private smartMine = System.Collections.Generic.HashSet<string>()
let mutable private smartGlobalsRaw: obj = null
let mutable private smartPluginUuid = ""

let private smartEventSeconds = 30.0
let private smartTouchSeconds = 10.0
/// A lone Smart Panel: the TV's state at the last look, and when it last changed.
let mutable private smartTvKey = ""
let mutable private smartAtvVolume = ""
let mutable private smartTvChangedAt = DateTime.MinValue
/// The last TV change was mute or the volume alone (Now Playing shows those already).
let mutable private smartTvVolumeOnly = false

/// A lone Smart Panel: a change elsewhere shows this long after its last update...
let private smartNewsSeconds = 10.0
/// ...at once for a scene, a sensor event or a change on the TV; anything else (Now Playing,
/// the air, a plug...) once what is shown has been on this long.
let private smartNewsHoldSeconds = 15.0
let private smartNewsAtOnce = set [ "scene"; "sensors"; "tvstatus" ]
/// A lone Smart Panel: what flashes on top now, and until when.
let mutable private smartFlashKind = ""
let mutable private smartFlashUntil = DateTime.MinValue
let mutable private smartAirWasPoor = false

/// Shared with the other Stream Decks through the helper: when each part last changed here
/// (or on the Stream Deck it came from).
let mutable private smartLayoutAt = DateTime.MinValue
let mutable private smartFlashAt = DateTime.MinValue
let mutable private smartOrderAt = DateTime.MinValue
/// The table light on (from the helper, which reads it), None when not known.
let mutable private tableLightOn: bool option = None

let mutable private smartSyncing = false
let mutable private smartSyncedAt = DateTime.MinValue

[<Emit("($0).getTime()")>]
let private epochMs(time: DateTime) : float = jsNative

[<Emit("new Date($0)")>]
let private ofEpochMs(ms: float) : DateTime = jsNative

let private msOf(time: DateTime) =
    if time = DateTime.MinValue then 0.0 else epochMs time

[<Emit("$0[$1]")>]
let private prop (o: obj) (key: string) : 'T = jsNative

[<Import("smartSync", "../SmartSync.js")>]
let private smartSyncJs(helperUrl: string, state: obj) : JS.Promise<obj> = jsNative

/// A lone Smart Panel: when each kind last had news, and the marks that tell of it.
let private smartNewsAt = System.Collections.Generic.Dictionary<string, DateTime>()
let mutable private smartNewsLive: string list = []

let mutable private smartNewsMarks =
    (DateTime.MinValue, DateTime.MinValue, DateTime.MinValue)

/// A lone Smart Panel: what it shows, since when, and the news it shows (if any).
let mutable private smartLoneKind = "" // "idle" for the sensor panel / air quality turns
let mutable private smartLoneShown = ""
let mutable private smartLoneSince = DateTime.MinValue
let mutable private smartLoneNews = ""

/// A lone Smart Panel with nothing else to show: the sensor panel and the air quality, in turn.
let private smartRotateSeconds = 30.0
/// ...but the air quality stays while the purifier reads PM above this.
let private smartAirKeepPm = 50.0
/// A lone panel: a turn on anything but Now Playing (while something plays) holds Now Playing.
let mutable private smartAirSwapHold = DateTime.MinValue
let private smartAirSwapHoldSeconds = 60.0

/// Nothing playing this long since the last play (paused or stopped), Now Playing gives up
/// its slot: after the layout goes back to Auto (30 s), it stays on a dial until then.
let private smartPausedSeconds = 120.0

let mutable private smartInverterUntil = DateTime.MinValue

/// The Apple TV reports media (Now Playing would not show "Nothing playing").
let mutable private smartNpMedia = false

/// Apple Music is what plays (the full layout then has track keys as well as 10 s skips).
let mutable private smartNpMusic = false

[<Emit("(function (i) { if (!i || !i.connected) return false; var s = i.state || ''; if (s === 'idle' || s === 'stopped' || s === '') return false; return !!i.title || s === 'playing' || s === 'paused'; })($0)")>]
let private npHasMedia(info: obj) : bool = jsNative

/// The layout the TV and Now Playing call for ("auto" or "album"), and the one last applied:
/// the layout changes only when this changes, so a layout picked with the layout key stays
/// until the next change. The TV's input counts once it has held for 5 s.
let mutable private smartWantLayout = ""
let mutable private smartWantApp = ""
/// What calls for the layout: the layout with the app (or input); a new app or a new start
/// switches again.
let mutable private smartWantKey = ""
let mutable private smartNotPlayingSince = DateTime.MinValue
let mutable private smartWantSeen = ""
let mutable private smartWantSince = DateTime.MinValue
let mutable private smartAppliedWant = ""
let mutable private smartTvInput = ""
let mutable private smartTvInputSince = DateTime.MinValue

/// The first AC in Homebridge (accessory id), for a Smart Panel with no AC action seen.
let mutable private smartFirstAc = ""

/// The Sensors panel rates a room Warm or Hot (and the AC is off): the AC on a dial.
let mutable private smartHot = false
let mutable private smartAcUntil = DateTime.MinValue
let mutable private smartSupplyOffSince = DateTime.MinValue
let mutable private smartSceneSeen = ""
let mutable private smartSceneUntil = DateTime.MinValue
let mutable private smartAirHigh = false
let mutable private smartSensorsSeen = ""
let mutable private smartSensorsUntil = DateTime.MinValue
let mutable private smartLastPlaying = DateTime.MinValue

/// The plugs the helper reads (id, name): every one can show on a Smart Panel key as an Energy
/// meter, without an Energy meter action set up for it. Read every few minutes.
let mutable private smartPlugs: (string * string)[] = [||]

/// The plugs in the Power Circuit and Inverter Circuit totals (id): the others are unused
/// (0 W or not accurate) and never shown.
let private smartTotalsPlugs() =
    smartSources
    |> Seq.filter(fun (KeyValue(key, _)) -> key.StartsWith "power:" || key.StartsWith "inverter:")
    |> Seq.collect(fun (KeyValue(_, (_, settings))) ->
        Domain.tryParse<Domain.ActionSetting> settings
        |> Option.bind(fun s -> s.PowerDeviceList)
        |> Option.defaultValue [||])
    |> Seq.map(fun plug -> plug.Id)
    |> Seq.distinct
    |> Array.ofSeq

// Outage watch (temporary, in place of the phone's automation) -------------------------------
// On the Homebridge Mac only: Power goes off once every Power Circuit plug stops answering (its
// read failed, or no answer after outageSlowSeconds) while an Inverter Circuit plug still answers
// (so a Wi-Fi or helper fault is not a power cut), and back on once a Power Circuit plug answers
// again for outageBackSeconds, if the watch turned it off. Uses the plug reads that show the
// watts (every poll interval). Healthy plugs sometimes take up to ~4.5 s, and single reads fail
// now and then, so neither alone counts. A freeze (this Mac out of memory, or the helper stuck)
// makes every read late at once: nothing counts as silent until 5 s after it. The Scene Controller's "Outage watch" switch off stops it
// (none picked: on).

let private outageSlowSeconds = 5.0
let private outageBackSeconds = 18.0
let private outageKey = "streamdeck-homebridge.outageOff"

[<Emit("(function (k) { try { return localStorage.getItem(k) || ''; } catch (e) { return ''; } })($0)")>]
let private outageLoad(key: string) : string = jsNative

[<Emit("(function (k, v) { try { localStorage.setItem(k, v); } catch (e) {} })($0, $1)")>]
let private outageSave (key: string) (value: string) : unit = jsNative

/// Power turned off by the watch (kept over a restart): only then does it turn it back on.
let mutable private outageOff = outageLoad outageKey = "1"
/// Since when the Power Circuit plugs answer again (the watch's Power off).
let mutable private outageBackSince: DateTime option = None
let mutable private outageNote = ""
let mutable private outageCheckPending = false
/// When the watch last looked, and when the last freeze ended (OutageWatch.fs).
let mutable private outageLookedAt: DateTime option = None
let mutable private outageFrozeUntil = DateTime.MinValue

/// The plugs in the circuit total of this kind ("power" or "inverter").
let private circuitPlugs(kind: string) =
    smartSources
    |> Seq.filter(fun (KeyValue(key, _)) -> key.StartsWith(kind + ":"))
    |> Seq.collect(fun (KeyValue(_, (_, settings))) ->
        Domain.tryParse<Domain.ActionSetting> settings
        |> Option.bind(fun s -> s.PowerDeviceList)
        |> Option.defaultValue [||])
    |> Seq.map(fun plug -> plug.Id, plug.Name)
    |> Seq.distinctBy fst
    |> Array.ofSeq

/// The helper on this Mac (the plugin on the Homebridge Mac reaches it at 127.0.0.1).
let private outageHelperLocal(url: string) =
    let u = url.ToLower()
    u.Contains "127.0.0.1" || u.Contains "localhost"

/// One look: starts the circuit plug reads that are due, then turns Power off or back on.
let private outageWatch(state: PluginInnerState) =
    let meterUrl = Domain.helperBase state.globals Domain.emptyActionSetting

    match sharedScene state with
    | Some cfg when meterUrl <> "" && outageHelperLocal meterUrl && cfg.SupplyId.IsSome ->
        let now = DateTime.Now
        let power = circuitPlugs "power"
        let inverter = circuitPlugs "inverter"
        let all = Array.append power inverter

        let queryOf id =
            $"device={Uri.EscapeDataString id}"

        let keyOf id =
            $"{meterUrl}|{queryOf id}"

        let maxAge = max 1.0 (float state.updateInterval - 0.5)

        // The reads due (the Smart Panel's and the Energy keys' reads land in the same place).
        for id, _ in all do
            let key = keyOf id

            let stale =
                match energyResults.TryGetValue key with
                | true, (_, at) -> (now - at).TotalSeconds >= maxAge
                | _ -> true

            if stale && not(energyInFlight.Contains key) then
                energyInFlight.Add key |> ignore
                energyStarted[key] <- now

                async {
                    let! result = Energy.fetchPower meterUrl (queryOf id)
                    energyResults[key] <- (result, DateTime.Now)
                    energyInFlight.Remove key |> ignore
                }
                |> Async.StartImmediate

        // Each plug's latest read: (started, "ok" / "failed" / "hung" / "waiting" / "none", seconds,
        // finished).
        let readOf id =
            let key = keyOf id

            match energyStarted.TryGetValue key with
            | true, started when energyInFlight.Contains key ->
                let took = (now - started).TotalSeconds
                started, (if took >= outageSlowSeconds then "hung" else "waiting"), took, now
            | true, started ->
                match energyResults.TryGetValue key with
                // The helper starting up (still looking for plugs) or not reached says nothing about the plug; a plug it cannot find counts as not answering.
                | true, (Energy.HelperOffline e, finished) when
                    [ "still looking"; "Helper offline"; "login"; "too old"; "helper URL" ]
                    |> List.exists(fun t -> e.Contains t)
                    ->
                    started, "unknown", (finished - started).TotalSeconds, finished
                | true, (Energy.HelperOffline _, finished) ->
                    started, "failed", (finished - started).TotalSeconds, finished
                | true, (_, finished) -> started, "ok", (finished - started).TotalSeconds, finished
                | _ -> started, "none", 0.0, now
            | _ -> DateTime.MinValue, "none", 0.0, now

        let kindOf id =
            let _, kind, _, _ = readOf id
            kind

        let frozeUntil =
            OutageWatch.frozeUntil
                outageSlowSeconds
                outageLookedAt
                now
                [|
                    for id, _ in all do
                        match readOf id with
                        | _, "ok", took, finished -> took, finished
                        | _ -> ()
                |]
                outageFrozeUntil

        // Logged once per freeze (several late reads come back one after the other).
        if (frozeUntil - outageFrozeUntil).TotalSeconds > outageSlowSeconds then
            state.replyAgent.Post
            <| PluginCommand.LogMessage
                "Outage watch: this Mac or the helper froze for a while, plugs not judged for the next 5 s"

        outageFrozeUntil <- frozeUntil
        outageLookedAt <- Some now
        let settled = (now - frozeUntil).TotalSeconds >= outageSlowSeconds

        let down id =
            let k = kindOf id
            settled && (k = "failed" || k = "hung")

        // A read still waiting: looked at again once it would count as hung.
        if
            not outageCheckPending
            && all |> Array.exists(fun (id, _) -> energyInFlight.Contains(keyOf id))
        then
            outageCheckPending <- true
            scheduleTimer.Value "" "outage" 1000

        let log(text: string) =
            if text <> outageNote then
                outageNote <- text
                state.replyAgent.Post <| PluginCommand.LogMessage text

        let plugStates() =
            let one(id, name) =
                let _, kind, took, _ = readOf id
                $"{name} {kind} {round(took * 10.0) / 10.0}s"

            let p = power |> Array.map one |> String.concat ", "
            let i = inverter |> Array.map one |> String.concat ", "
            $"Power Circuit: {p} | Inverter Circuit: {i}"

        let allDown = power.Length > 0 && power |> Array.forall(fst >> down)
        let anyAnswering = power |> Array.exists(fun (id, _) -> kindOf id = "ok")

        // Since when every Power Circuit plug has been silent (the latest of their reads' start).
        let downSince =
            power
            |> Array.map(fun (id, _) ->
                let started, _, _, _ = readOf id
                started)
            |> Array.fold max DateTime.MinValue

        // One Inverter Circuit plug answering in a read that finished after that: the helper and
        // the Wi-Fi are fine.
        let inverterUp =
            inverter
            |> Array.exists(fun (id, _) ->
                let _, kind, _, finished = readOf id
                kind = "ok" && finished > downSince)

        let enabled = SceneStatus.isOn state.characteristics cfg.OutageWatchId <> Some false
        let supply = SceneStatus.isOn state.characteristics cfg.SupplyId

        if not enabled then
            outageBackSince <- None
            log "Outage watch: off (its switch is off)"
            state
        elif supply = Some true && allDown && inverterUp then
            outageOff <- true
            outageSave outageKey "1"
            outageBackSince <- None
            log $"Outage watch: every Power Circuit plug not answering -> Power off. {plugStates()}"
            writeAc state "" cfg.SupplyId.Value "On" 0.0
        elif supply = Some true then
            if outageOff then
                outageOff <- false
                outageSave outageKey ""

            outageBackSince <- None

            if allDown then
                log
                    $"Outage watch: every Power Circuit plug not answering, but no Inverter Circuit plug either (helper or Wi-Fi?) -> Power left on. {plugStates()}"
            else
                log
                    $"Outage watch: watching {power.Length} Power Circuit plugs, {inverter.Length} on the Inverter Circuit"

            state
        elif supply = Some false && outageOff then
            // The wait starts once a plug answers and restarts only if every Power Circuit plug goes silent again (a read still in flight is not silence).
            if anyAnswering || (outageBackSince.IsSome && not allDown) then
                match outageBackSince with
                | None ->
                    outageBackSince <- Some now

                    log
                        $"Outage watch: a Power Circuit plug answers again, Power back on in {int outageBackSeconds} s. {plugStates()}"

                    state
                | Some since when (now - since).TotalSeconds >= outageBackSeconds ->
                    outageOff <- false
                    outageSave outageKey ""
                    outageBackSince <- None
                    log $"Outage watch: Power Circuit plugs answering -> Power on. {plugStates()}"
                    writeAc state "" cfg.SupplyId.Value "On" 1.0
                | Some _ ->
                    // Checked again before the next poll if that comes later than the wait.
                    if not outageCheckPending then
                        outageCheckPending <- true
                        scheduleTimer.Value "" "outage" 1000

                    state
            else
                if outageBackSince.IsSome then
                    log "Outage watch: the Power Circuit plugs silent again, Power stays off"

                outageBackSince <- None
                state
        else
            outageBackSince <- None
            state
    | _ -> state

// Claude Code status -------------------------------------------------------------------------
// A Claude key or dial shows what Claude Code is doing on the Mac with the helper (GET /claude),
// and, after a press, the plan usage for a while. Works on any Stream Deck that reaches the helper.

[<Emit("Date.now() / 1000")>]
let private claudeEpoch() : float = jsNative

/// Claude keys and dials on screen: (is a dial, title, what is drawn now).
let private claudeActions =
    System.Collections.Generic.Dictionary<string, bool * string * string>()

/// Keys and dials showing the usage page, until when.
let private claudeUsageUntil =
    System.Collections.Generic.Dictionary<string, DateTime>()

let private claudeUsageSeconds = 20.0
let private claudeAskSeconds = 3.0
let mutable private claudeSnapshot: Result<Claude.Snapshot, string> option = None
let mutable private claudeAskedAt = DateTime.MinValue
let private postClaudeRedraw = ref(fun () -> ())

/// No Claude key or dial of its own on the page (only Smart Panels showing it).
let private claudeForSmartPanel() =
    claudeActions.Keys |> Seq.forall smartPanels.ContainsKey

let private claudeCount(state: string) =
    match claudeSnapshot with
    | Some(Ok s) -> s.Sessions |> Array.filter(fun x -> x.State = state) |> Array.length
    | _ -> 0

/// Smart Panel: a session waits for the person (the first key, while the mains is on)...
let private claudeWaiting() =
    claudeForSmartPanel() && claudeCount "waiting" > 0

/// ...or works (ahead of the filter and the mains key; in a power cut only a key nothing else
/// needs).
let private claudeBusy() =
    claudeForSmartPanel()
    && (claudeCount "working" > 0 || claudeCount "waiting" > 0)

let private renderClaude(state: PluginInnerState) =
    let now = DateTime.Now

    for KeyValue(context, (isDial, title, drawn)) in Seq.toArray claudeActions do
        let page =
            match claudeUsageUntil.TryGetValue context with
            | true, until when now < until -> 1
            | _ -> 0

        let model = Claude.model title page claudeSnapshot (claudeEpoch())
        let signature = Claude.signature model

        if signature <> drawn then
            claudeActions[context] <- (isDial, title, signature)

            if isDial then
                state.replyAgent.Post
                <| PluginCommand.SetFeedback(context, box {| canvas = Claude.renderDial model |})
            else
                let image: Dto.SetImagePayload = {
                    image = Claude.renderKey model
                    target = None
                    state = None
                }

                state.replyAgent.Post <| PluginCommand.SetImage(context, image)

let private trackClaude (context: string) (isDial: bool) (settings: obj) =
    let title =
        Domain.tryParse<Domain.ActionSetting> settings
        |> Option.bind(fun s -> s.Label)
        |> Option.defaultValue ""

    claudeActions[context] <- (isDial, title.Trim(), "")

/// Asks the helper what Claude Code is doing, every few seconds while a Claude key is on screen.
let private claudeWatch(state: PluginInnerState) =
    let url = Domain.helperBase state.globals Domain.emptyActionSetting
    let now = DateTime.Now

    if
        (claudeActions.Count > 0 || smartPanels.Count > 0)
        && (now - claudeAskedAt).TotalSeconds >= claudeAskSeconds
    then
        claudeAskedAt <- now

        if url = "" then
            claudeSnapshot <- Some(Error "Set the helper URL")
        else
            async {
                let! result = Claude.fetch url
                claudeSnapshot <- Some result
                postClaudeRedraw.Value()
            }
            |> Async.StartImmediate

/// A press (key, dial or touch): the usage page for a while, or back to the sessions.
let private pressClaude (state: PluginInnerState) (context: string) =
    let now = DateTime.Now

    match claudeUsageUntil.TryGetValue context with
    | true, until when now < until -> claudeUsageUntil.Remove context |> ignore
    | _ ->
        claudeUsageUntil[context] <- now.AddSeconds claudeUsageSeconds
        scheduleTimer.Value "" "claude" (int(claudeUsageSeconds * 1000.0) + 100)

    claudeAskedAt <- DateTime.MinValue
    renderClaude state

// Bathroom freshener -------------------------------------------------------------------------
// On the Mac running the helpers only, like the outage watch: the rules are in Freshener.fs, the spray goes
// through the helper app on this Mac. The last spray is kept over a restart.

let private freshKey = "streamdeck-homebridge.lastSpray"

let mutable private freshState =
    match Double.TryParse(outageLoad freshKey) with
    | true, v -> Freshener.start v
    | _ -> Freshener.start 0.0

[<Emit("Date.now() / 1000")>]
let private epochNow() : float = jsNative

let mutable private freshSetup = ""

/// Why the last spray happened ("visit", "came home", "pressed"), kept over a restart.
let private freshReasonKey = "streamdeck-homebridge.lastSprayReason"
let mutable private freshReason = outageLoad freshReasonKey
/// A passing line on the Freshener keys: (text, tone, until).
let mutable private freshNote = ("", "", DateTime.MinValue)

/// Freshener keys and dials on screen: (is a dial, title, what is drawn now).
let private freshActions =
    System.Collections.Generic.Dictionary<string, bool * string * string>()

let private postFreshRedraw = ref(fun () -> ())
/// Gives up an ask to another Stream Deck that got no answer (set below).
let private freshGiveUp = ref(fun () -> ())

/// The freshener's battery and built-in timer, and when they were last asked for.
let mutable private freshDevice: Freshener.Device option = None
let mutable private freshAskedAt = DateTime.MinValue
let mutable private freshReadAt = DateTime.MinValue

/// Keys waiting for a second press, until when, and whether it resets the refill (after a hold)
/// or sprays (Smart Panel keys only: they can change by themselves just as they are pressed).
let private freshPrimed =
    System.Collections.Generic.Dictionary<string, bool * DateTime>()

/// When each key or dial went down, and how long a hold is.
let private freshDownAt = System.Collections.Generic.Dictionary<string, DateTime>()
let private freshHold = TimeSpan.FromMilliseconds 600.0
let mutable private freshResetting = false

/// How long after a spray the Freshener takes a Smart Panel key ahead of the plugs.
let private freshNewsSeconds = 120.0

/// Spraying now, or sprayed a moment ago.
let private freshNews() =
    freshState.Sending
    || epochNow() - freshState.LastSpray < freshNewsSeconds

/// Set up on this Mac, and no Freshener key or dial of its own on the page.
let private freshForSmartPanel() =
    freshSetup <> ""
    && freshActions.Keys |> Seq.forall smartPanels.ContainsKey

let private renderFreshener(state: PluginInnerState) =
    freshGiveUp.Value()
    let text, tone, until = freshNote

    let note = if DateTime.Now < until then text, tone else "", ""

    for KeyValue(context, (isDial, title, drawn)) in Seq.toArray freshActions do
        let note =
            match freshPrimed.TryGetValue context with
            | true, (true, until) when DateTime.Now < until -> "Press: reset refill", "warn"
            | true, (false, until) when DateTime.Now < until -> "Press again", "accent"
            | _ -> note

        let model =
            Freshener.model title freshState freshDevice freshReason note (epochNow())

        let signature = Freshener.signature model

        if signature <> drawn then
            freshActions[context] <- (isDial, title, signature)

            if isDial then
                state.replyAgent.Post
                <| PluginCommand.SetFeedback(
                    context,
                    box {|
                        canvas = Freshener.renderDial model
                    |}
                )
            else
                let image: Dto.SetImagePayload = {
                    image = Freshener.renderKey model
                    target = None
                    state = None
                }

                state.replyAgent.Post <| PluginCommand.SetImage(context, image)

/// The battery and timer: the helper's last reading (it reads them after every spray) once a
/// minute; from the freshener itself when that is over 6 h old, or 15 min while it says that
/// something is wrong (batteries replaced, the timer turned off since).
let private freshDeviceWatch(state: PluginInnerState) =
    let url = Domain.helperBase state.globals Domain.emptyActionSetting
    let now = DateTime.Now

    if
        url <> ""
        && outageHelperLocal url
        && not freshState.Sending
        && not freshResetting
        && (freshSetup <> "" || freshActions.Count > 0)
        && (now - freshAskedAt).TotalSeconds >= 60.0
    then
        freshAskedAt <- now

        let maxAge =
            if (Freshener.warning freshDevice).IsSome then
                900.0
            else
                21600.0

        let old =
            freshDevice
            |> Option.exists(fun d -> epochNow() - d.ReadAt < maxAge)
            |> not

        // Not before the helper's last reading has been seen; at most every 15 min.
        let read =
            old
            && freshReadAt <> DateTime.MinValue
            && (now - freshReadAt).TotalSeconds >= 900.0

        if read then
            freshReadAt <- now
        elif freshReadAt = DateTime.MinValue then
            freshReadAt <- now.AddSeconds -900.0

        async {
            let! device = Freshener.deviceInfo read

            if device.IsSome then
                let before = Freshener.warning freshDevice
                freshDevice <- device
                let after = Freshener.warning device

                if after <> before then
                    let text =
                        after
                        |> Option.map fst
                        |> Option.defaultValue "battery and timer fine"

                    state.replyAgent.Post <| PluginCommand.LogMessage $"Freshener: {text}"

                postFreshRedraw.Value()
        }
        |> Async.StartImmediate

let private trackFreshener (context: string) (isDial: bool) (settings: obj) =
    let title =
        Domain.tryParse<Domain.ActionSetting> settings
        |> Option.bind(fun s -> s.Label)
        |> Option.defaultValue ""

    freshActions[context] <- (isDial, title.Trim(), "")

/// This Stream Deck runs next to the freshener's helper app: only it sprays. The others show what
/// it shares through the Now Playing helper.
let private freshOnThisMac(state: PluginInnerState) =
    let url = Domain.helperBase state.globals Domain.emptyActionSetting
    url <> "" && outageHelperLocal url

/// A press on another Stream Deck goes through the Now Playing helper as an ask, which this one
/// carries out and answers. An ask is its time (epoch ms).
/// The last ask carried out here, kept over a restart: none is ever carried out twice.
let private freshAskKey = "streamdeck-homebridge.lastFreshAsk"

let mutable private freshAskDone =
    match Double.TryParse(outageLoad freshAskKey) with
    | true, v -> v
    | _ -> 0.0

/// The answer to it: ask, text, when (epoch ms).
let mutable private freshAnswer: (float * string * float) option = None

/// The ask this Stream Deck waits on: "spray" or "refill", and the ask.
let mutable private freshAsked: (string * float) option = None
/// Over this old it is given up here (the asked Stream Deck no longer takes it by then).
let private freshAskWaitMs = 50000.0

let private freshAnswerAsk (ask: float) (text: string) =
    if ask > 0.0 then
        freshAnswer <- Some(ask, text, Math.Floor(epochNow() * 1000.0))

let private freshSprayNote(text: string) =
    if text = "sprayed" then
        "Sprayed", "good", DateTime.Now.AddSeconds 4.0
    elif text.StartsWith "sent" then
        "Sent, not confirmed", "warn", DateTime.Now.AddSeconds 10.0
    else
        text, "warn", DateTime.Now.AddSeconds 10.0

let private freshRefillNote(text: string) =
    if text = "refill reset" then
        "Refill reset", "good", DateTime.Now.AddSeconds 6.0
    else
        text, "warn", DateTime.Now.AddSeconds 10.0

/// The ask was answered, or given up.
let private freshAskOver(text: string) =
    match freshAsked with
    | Some(what, _) ->
        freshAsked <- None
        freshResetting <- false
        freshState <- { freshState with Sending = false }

        freshNote <-
            (if what = "refill" then
                 freshRefillNote text
             else
                 freshSprayNote text)

        postFreshRedraw.Value()
    | None -> ()

freshGiveUp.Value <-
    fun () ->
        match freshAsked with
        | Some(_, ask) when epochNow() * 1000.0 - ask > freshAskWaitMs -> freshAskOver "No answer, other Mac"
        | _ -> ()

/// Asks the Stream Deck next to the freshener's helper app for a spray or a refill reset.
let private freshAskOther(what: string) =
    freshAsked <- Some(what, Math.Floor(epochNow() * 1000.0))

    if what = "refill" then
        freshResetting <- true
        freshNote <- ("Resetting refill…", "accent", DateTime.Now.AddSeconds 50.0)
    else
        freshState <- { freshState with Sending = true }

/// The last spray and the battery, for the other Stream Decks, an ask and the answer to one:
/// key, value, since (epoch ms).
let private freshToShare(state: PluginInnerState) = [
    if freshOnThisMac state then
        if freshState.LastSpray > 0.0 then
            "freshener", freshReason, freshState.LastSpray * 1000.0

        match freshDevice with
        | Some d -> "freshenerdevice", $"{d.BatteryMv}|{d.TimerMin}", d.ReadAt * 1000.0
        | None -> ()

        match freshAnswer with
        | Some(ask, text, at) -> "fresheneranswer", $"{ask}|{text}", at
        | None -> ()
    else
        match freshAsked with
        | Some(what, ask) -> "freshenerask", what, ask
        | None -> ()
]

/// Sends one spray (freshState.Sending is already set) and notes its answer.
let private sendSpray (state: PluginInnerState) (reason: string) (ask: float) =
    let log(text: string) =
        state.replyAgent.Post <| PluginCommand.LogMessage $"Freshener: {text}"

    async {
        let! sent, text = Freshener.spray()
        let at = epochNow()
        freshState <- Freshener.answered freshState at sent

        if sent then
            freshReason <- reason
            outageSave freshKey (string at)
            outageSave freshReasonKey reason

        freshNote <- freshSprayNote text
        freshAnswerAsk ask text
        log $"spray ({reason}): {text}"
        // The helper reads the battery right after the spray: shown soon after.
        freshAskedAt <- DateTime.Now.AddSeconds -52.0
        postFreshRedraw.Value()
    }
    |> Async.StartImmediate

/// Tells the freshener a new refill is in (no spray).
let private sendRefillReset (state: PluginInnerState) (ask: float) =
    freshResetting <- true
    freshNote <- ("Resetting refill…", "accent", DateTime.Now.AddSeconds 25.0)

    async {
        let! text = Freshener.resetRefill()
        freshResetting <- false

        freshNote <- freshRefillNote text
        freshAnswerAsk ask text

        state.replyAgent.Post
        <| PluginCommand.LogMessage $"Freshener: refill reset asked: {text}"

        scheduleTimer.Value "" "freshener" (if text = "refill reset" then 6100 else 10100)
        postFreshRedraw.Value()
    }
    |> Async.StartImmediate

/// What another Stream Deck shared: the last spray and battery to show, an ask, its answer.
let private freshAdopt (state: PluginInnerState) (key: string) (value: string) (since: float) =
    let at = since / 1000.0

    if freshOnThisMac state then
        // Only a recent ask, and once: it never sprays late, or again after a restart.
        if
            key = "freshenerask"
            && Freshener.takesAsk freshAskDone since (epochNow() * 1000.0)
        then
            freshAskDone <- since
            outageSave freshAskKey (string since)

            if freshState.Sending || freshResetting then
                freshAnswerAsk since "Busy, try again"
            elif value = "refill" then
                sendRefillReset state since
            elif value = "spray" then
                freshState <- { freshState with Sending = true }
                sendSpray state "pressed" since

            postFreshRedraw.Value()
    else
        match key, value.Split '|' with
        | "freshener", _ when at > freshState.LastSpray ->
            freshState <- { freshState with LastSpray = at }
            freshReason <- value
            postFreshRedraw.Value()
        | "freshenerdevice", [| mv; timer |] when freshDevice |> Option.forall(fun d -> at > d.ReadAt) ->
            freshDevice <-
                Some {
                    BatteryMv = int mv
                    TimerMin = int timer
                    ReadAt = at
                }

            postFreshRedraw.Value()
        | "fresheneranswer", [| ask; text |] when freshAsked |> Option.exists(fun (_, a) -> a = float ask) ->
            freshAskOver text
        | _ -> ()

/// A press: one spray now, whatever the rules say (not while one is on its way). On a Smart
/// Panel key, the second press within 5 s. After a hold, the next press within 5 s resets the
/// refill instead.
let private releaseFreshener (state: PluginInnerState) (context: string) =
    let url = Domain.helperBase state.globals Domain.emptyActionSetting
    let now = DateTime.Now

    let held =
        match freshDownAt.TryGetValue context with
        | true, at -> now - at >= freshHold
        | _ -> false

    let offered =
        match freshPrimed.TryGetValue context with
        | true, (refill, until) when now < until -> Some refill
        | _ -> None

    freshDownAt.Remove context |> ignore
    freshPrimed.Remove context |> ignore

    let ask refill =
        freshNote <- ("", "", DateTime.MinValue)
        freshPrimed[context] <- (refill, now.AddSeconds 5.0)
        scheduleTimer.Value "" "freshener" 5100

    let here = freshOnThisMac state

    if url = "" then
        freshNote <- ("Set the helper URL", "warn", DateTime.Now.AddSeconds 6.0)
    elif freshState.Sending || freshResetting then
        ()
    elif offered = Some true then
        if here then
            sendRefillReset state 0.0
        else
            freshAskOther "refill"
    elif held then
        ask true
    elif smartPanels.ContainsKey context && offered.IsNone then
        ask false
    else if here then
        freshState <- { freshState with Sending = true }
        sendSpray state "pressed" 0.0
    else
        freshAskOther "spray"

    renderFreshener state

let private freshenerWatch(state: PluginInnerState) =
    let url = Domain.helperBase state.globals Domain.emptyActionSetting

    let log(text: string) =
        state.replyAgent.Post <| PluginCommand.LogMessage $"Freshener: {text}"

    match sharedScene state with
    | Some {
               FreshLightId = Some light
               FreshDoorId = Some door
               SomeoneHomeId = Some home
               FreshHumidityId = humidity
               FreshShowerId = shower
           } when url <> "" && outageHelperLocal url ->
        let setup = $"{light}|{door}|{home}|{humidity}|{shower}"

        if setup <> freshSetup then
            freshSetup <- setup
            log "watching the bathroom"

        // The same /sensors read as the Sensors keys and Smart Panels.
        let key = $"sensors|{url}"
        let now = DateTime.Now
        let maxAge = max 1.0 (float state.updateInterval - 0.5)

        let age =
            match sensorResults.TryGetValue key with
            | true, (_, at) -> (now - at).TotalSeconds
            | _ -> Double.MaxValue

        if age >= maxAge && not(energyInFlight.Contains key) then
            energyInFlight.Add key |> ignore
            energyStarted[key] <- now

            async {
                let! result = Sensors.fetch url false
                sensorResults[key] <- (result, DateTime.Now)
                energyInFlight.Remove key |> ignore
            }
            |> Async.StartImmediate

        // An offline sensor or an old read says nothing.
        let sensor(id: string) =
            match sensorResults.TryGetValue key with
            | true, (Ok sensors, at) when (now - at).TotalSeconds < 30.0 ->
                sensors |> Array.tryFind(fun s -> s.Id = id && s.Online)
            | _ -> None

        let result =
            Freshener.step freshState {
                Now = epochNow()
                Home = SceneStatus.isActive state.characteristics home
                Light = SceneStatus.isActive state.characteristics light
                DoorOpen = sensor door |> Option.bind(fun s -> s.Open)
                Humidity = humidity |> Option.bind sensor |> Option.bind(fun s -> s.Humidity)
                Shower = SceneStatus.isOn state.characteristics shower
            }

        freshState <- result.State
        result.Note |> Option.iter log

        if result.Spray then
            match result.State.Pending with
            | Some p when p.Reason = "someone came home" -> sendSpray state "came home" 0.0
            | _ -> sendSpray state "visit" 0.0
    | _ ->
        if freshSetup <> "" then
            freshSetup <- ""
            freshState <- Freshener.start freshState.LastSpray
            log "off (light, door, Someone home or the helper on this Mac not set)"

/// The total shown on keys: the Inverter Circuit, unless the Power Circuit draws more.
let mutable private smartTotalKind = "inverter"

/// Meters (kinds) of those plugs drawing over 200 W (kept 30 s): only they show.
let mutable private smartActiveMeters: Set<string> = Set.empty
/// Plugs drawing power now (over 2 W): the only ones a spare key shows (an off plug says nothing).
let mutable private smartOnMeters: Set<string> = Set.empty

let private smartMeterSeen =
    System.Collections.Generic.Dictionary<string, DateTime>()

/// Energy meters above their Smart Panel mark: until when they stay shown.
let private smartMeterUntil =
    System.Collections.Generic.Dictionary<string, DateTime>()

let private smartCheckedAt =
    System.Collections.Generic.Dictionary<string, DateTime>()

let private smartInFlight = System.Collections.Generic.HashSet<string>()

/// What an action's setup is to a Smart Panel, if anything.
let private smartKindOf (action: string) (settings: obj) =
    if action = Domain.ActionName.NowPlaying then
        Some "nowplaying"
    elif action = Domain.ActionName.TvStatus then
        Some "tvstatus"
    elif action = Domain.ActionName.Purifier then
        Some "purifier"
    elif action = Domain.ActionName.Washer then
        Some "washer"
    elif action = Domain.ActionName.Freshener then
        Some "freshener"
    elif action = Domain.ActionName.Claude then
        Some "claude"
    elif action = Domain.ActionName.Ac then
        Some "ac"
    elif action = Domain.ActionName.AirQuality then
        Some "airquality"
    elif action = Domain.ActionName.Sensors then
        Some "sensors"
    elif action = Domain.ActionName.Energy then
        match Domain.tryParse<Domain.ActionSetting> settings with
        | Some { PowerDevice = Some id } -> Some $"meter:{id}"
        | _ -> None
    elif action = Domain.ActionName.Readout then
        match Domain.tryParse<Domain.ActionSetting> settings with
        | Some {
                   AccessoryId = Some id
                   CharacteristicType = Some t
               } -> Some $"readout:{id}|{t}"
        | _ -> None
    elif action = Domain.ActionName.EnergyTotal then
        let label =
            Domain.tryParse<Domain.ActionSetting> settings
            |> Option.bind(fun s -> s.Label)
            |> Option.defaultValue ""

        let label = label.ToLower()

        if label.Contains "inverter" then Some "inverter"
        elif label.Contains "power circuit" then Some "power"
        else None
    else
        None

/// Which action each borrowed setup came from this session: another action of the same kind
/// does not replace it on every page change (only an edit does).
let private smartSourceContext =
    System.Collections.Generic.Dictionary<string, string>()

/// Setups changed and not saved yet: saved once, at the next poll.
let mutable private smartDirty = false

/// Saves the borrowed setups to the global settings (kept with everything else there).
let private smartSave(state: PluginInnerState) =
    smartDirty <- false

    if not(isNull smartGlobalsRaw) && smartPluginUuid <> "" then
        let all = emptyObj()

        for KeyValue(key, (action, settings)) in smartSources do
            setProp
                all
                key
                (box {|
                    action = action
                    settings = settings
                |})

        let order = emptyObj()

        for KeyValue(key, slot) in smartOrder do
            setProp order key (box slot)

        supplyDirty <- false

        let supply =
            match supplyOn with
            | Some on ->
                toJson(
                    box {|
                        on = on
                        since = supplySince.ToString("o")
                        lastOutage = supplyLastOutage
                    |}
                )
            | None -> null

        let raw =
            assignObj
                smartGlobalsRaw
                (box {|
                    SmartSources = toJson all
                    SmartOrder = toJson order
                    Supply = supply
                |})

        smartGlobalsRaw <- raw

        state.replyAgent.Post
        <| PluginCommand.SetGlobalSettings(smartPluginUuid, raw)

/// Keys a Smart Panel can borrow: the main one of each kind (not a Now Playing skip button or
/// cover quarter, not an AC temperature key, not a purifier fan or mode key).
let private smartMainKey (action: string) (settings: obj) =
    match Domain.tryParse<Domain.ActionSetting> settings with
    | Some setting ->
        if action = Domain.ActionName.NowPlaying then
            (setting.KeyDisplay |> Option.defaultValue "artwork") = "artwork"
        elif action = Domain.ActionName.Ac then
            (setting.AcKey |> Option.defaultValue "power") = "power"
        elif action = Domain.ActionName.Purifier then
            let key = setting.AcKey |> Option.defaultValue "power"
            key = "power" || key = "info"
        else
            true
    | None -> false

/// An action appeared (edited: its settings changed): keep its setup for Smart Panels.
let private smartNote (action: string) (context: string) (controller: string) (settings: obj) (edited: bool) =
    match smartKindOf action settings with
    | Some kind when controller = "Encoder" || smartMainKey action settings ->
        let key = kind + ":" + controller

        let mayReplace =
            edited
            || not(smartMine.Contains key)
            || (match smartSourceContext.TryGetValue key with
                | true, c -> c = context
                | _ -> true)

        let changed =
            match smartSources.TryGetValue key with
            | true, (a, s) -> a <> action || toJson s <> toJson settings
            | _ -> true

        if mayReplace then
            smartMine.Add key |> ignore
            smartSourceContext[key] <- context

            if changed then
                smartSources[key] <- (action, settings)
                smartDirty <- true
    | _ -> ()

/// The global settings arrived: the setups saved there, and ours saved again if they were lost
/// (the property inspector saves the global settings it loaded, maybe before ours).
let private smartLoad (state: PluginInnerState) (raw: obj) =
    smartGlobalsRaw <- raw
    let stored = parseJsonObj(smartSourcesText raw)
    let mutable resave = false

    for key in keysOf stored do
        let entry = getProp stored key
        let action: string = unbox(getProp entry "action")
        let settings = getProp entry "settings"

        if smartMine.Contains key then
            match smartSources.TryGetValue key with
            | true, (a, s) when a <> action || toJson s <> toJson settings -> resave <- true
            | _ -> ()
        elif not(isNull action) then
            smartSources[key] <- (action, settings)

    for key in smartMine do
        if isNull(getProp stored key) then
            resave <- true

    let order = parseJsonObj(smartOrderText raw)

    // The supply as saved, used once the first reading after a start agrees with it.
    if supplyOn.IsNone && supplyStored.IsNone then
        let saved = parseJsonObj(supplyText raw)

        match getProp saved "on", getProp saved "since" with
        | :? bool as on, (:? string as since) ->
            let last =
                match getProp saved "lastOutage" with
                | :? float as f -> f
                | _ -> 0.0

            match DateTime.TryParse since with
            | true, at -> supplyStored <- Some(on, at, last)
            | _ -> ()
        | _ -> ()

    for key in keysOf order do
        if key.StartsWith "v2|" && not(smartOrder.ContainsKey key) then
            match getProp order key with
            | :? float as slot -> smartOrder[key] <- int slot
            | _ -> ()

    if resave then
        smartSave state

/// The scene dial at rest: the sensor status ("") or, with the sensor panel on another panel
/// (temperature and humidity there), starting on the scene page ("scene"; taps still go
/// through every page), so the two never match.
let mutable private smartSceneRest = ""

/// The action a Smart Panel uses to show a kind, with the settings it gets.
let private smartSourceFor (isEncoder: bool) (kind: string) : (string * obj) option =
    // The scene: the scene switcher on a dial (Scene Controller, Dynamic); on a key the Sensors
    // scene panel.
    // The scene on a dial: the sensor status until the dial is touched, then the scene switcher
    // (see smartSceneDial).
    if kind = "scene" && isEncoder then
        let control: obj = if smartSceneRest = "scene" then box "start:scene" else null

        match smartSources.TryGetValue "sensors:Encoder" with
        | true, (action, settings) -> Some(action, assignObj settings (box {| Control = control |}))
        | _ ->
            match smartSources.TryGetValue "sensors:Keypad" with
            | true, (action, settings) -> Some(action, assignObj settings (box {| Control = control |}))
            | _ -> Some(Domain.ActionName.SceneController, emptyObj())
    // Purifier readings on keys: PM2.5, PM10, filter.
    elif kind.StartsWith "aqi:" then
        let found =
            match smartSources.TryGetValue "purifier:Keypad" with
            | true, v -> Some v
            | _ ->
                match smartSources.TryGetValue "purifier:Encoder" with
                | true, v -> Some v
                | _ -> None

        found
        |> Option.map(fun (action, settings) ->
            action,
            assignObj
                settings
                (box {|
                    AcKey = "info"
                    Control = "info:" + kind.Substring 4
                |}))
    elif kind = "scene" || kind = "scenepanel" then
        let found =
            match smartSources.TryGetValue "sensors:Keypad" with
            | true, v -> Some v
            | _ ->
                match smartSources.TryGetValue "sensors:Encoder" with
                | true, v -> Some v
                | _ -> None

        found
        |> Option.map(fun (action, settings) -> action, assignObj settings (box {| Control = "scene" |}))
    // One Scene Controller key for every scene and the bedroom (Dynamic: each press shows the
    // next, set 2 s after the last press).
    elif kind = "scenekey" then
        Some(Domain.ActionName.SceneController, emptyObj())
    // Scene Controller buttons from the shared scene setup: Movie Mode (and, picked on a
    // panel, the bedroom).
    elif kind = "bedroom" || kind = "movie" || kind.StartsWith "scene:" then
        Some(Domain.ActionName.SceneController, box {| Control = kind |})
    // Now Playing on one key (the whole cover), after it has given up its dial while the
    // Apple TV still reports media.
    elif kind = "npkey" then
        let base' =
            match smartSources.TryGetValue "nowplaying:Keypad" with
            | true, (_, settings) -> settings
            | _ ->
                match smartSources.TryGetValue "nowplaying:Encoder" with
                | true, (_, settings) -> settings
                | _ -> emptyObj()

        Some(
            Domain.ActionName.NowPlaying,
            assignObj
                base'
                (box {|
                    KeyDisplay = "artwork"
                    KeyCommand = "play_pause"
                |})
        )
    // Now Playing over the keys: a quarter of the cover, or a skip / track key.
    elif kind.StartsWith "np:" then
        let part = kind.Substring 3

        let base' =
            match smartSources.TryGetValue "nowplaying:Keypad" with
            | true, (_, settings) -> settings
            | _ ->
                match smartSources.TryGetValue "nowplaying:Encoder" with
                | true, (_, settings) -> settings
                | _ -> emptyObj()

        let overrides =
            match part with
            | "tl"
            | "tr"
            | "bl"
            | "br" ->
                box {|
                    KeyDisplay = part
                    KeyCommand = "play_pause"
                |}
            | command ->
                box {|
                    KeyDisplay = "button"
                    KeyCommand = command
                |}

        Some(Domain.ActionName.NowPlaying, assignObj base' overrides)
    // The Sensors motion panel.
    // A second purifier dial, held on its air page (PM2.5, PM10).
    elif kind = "purifierair" then
        let found =
            match smartSources.TryGetValue "purifier:Encoder" with
            | true, v -> Some v
            | _ ->
                match smartSources.TryGetValue "purifier:Keypad" with
                | true, v -> Some v
                | _ -> None

        found
        |> Option.map(fun (action, settings) -> action, assignObj settings (box {| Control = "page:1"; AcKey = null |}))
    elif
        kind = "motion"
        || kind = "doors"
        || kind = "supply"
        || kind = "humidity"
    then
        let found =
            match smartSources.TryGetValue("sensors:" + (if isEncoder then "Encoder" else "Keypad")) with
            | true, v -> Some v
            | _ ->
                match smartSources.TryGetValue("sensors:" + (if isEncoder then "Keypad" else "Encoder")) with
                | true, v -> Some v
                | _ -> None

        found
        |> Option.map(fun (action, settings) -> action, assignObj settings (box {| Control = kind |}))
    else
        let mine = kind + ":" + (if isEncoder then "Encoder" else "Keypad")
        let other = kind + ":" + (if isEncoder then "Keypad" else "Encoder")

        let found =
            match smartSources.TryGetValue mine with
            | true, v -> Some v
            | _ when kind = "airquality" && not isEncoder -> None // a dial-only action
            | _ ->
                match smartSources.TryGetValue other with
                | true, v -> Some v
                | _ when kind = "nowplaying" -> Some(Domain.ActionName.NowPlaying, emptyObj())
                | _ when kind = "tvstatus" -> Some(Domain.ActionName.TvStatus, emptyObj())
                | _ when kind = "freshener" -> Some(Domain.ActionName.Freshener, emptyObj())
                | _ when kind = "claude" -> Some(Domain.ActionName.Claude, emptyObj())
                | _ -> None

        // A plug the helper reads, with no Energy meter action seen for it; the first AC in
        // Homebridge, with no AC action seen.
        let found =
            match found with
            | None when kind = "ac" && smartFirstAc <> "" ->
                Some(Domain.ActionName.Ac, box {| AccessoryId = smartFirstAc |})
            | None when kind.StartsWith "meter:" ->
                smartPlugs
                |> Array.tryFind(fun (id, _) -> "meter:" + id = kind)
                |> Option.map(fun (id, name) ->
                    Domain.ActionName.Energy,
                    box {|
                        PowerDevice = id
                        PowerDeviceName = name
                    |})
            | other -> other

        found
        |> Option.map(fun (action, settings) ->
            // Dynamic pages; a purifier key shows readings (a press only steps through them);
            // a Now Playing key shows the whole cover.
            let overrides =
                if kind = "purifier" && not isEncoder then
                    box {| AcKey = "info"; Control = null |}
                elif kind = "nowplaying" && not isEncoder then
                    box {| KeyDisplay = "artwork" |}
                else
                    box {| Control = null |}

            action, assignObj settings overrides)

let private smartSetting(kind: string) =
    smartSourceFor true kind
    |> Option.orElse(smartSourceFor false kind)
    |> Option.bind(fun (_, s) -> Domain.tryParse<Domain.ActionSetting> s)
    |> Option.defaultValue Domain.emptyActionSetting

/// Runs a background read when the last one is older than maxAge (and none is running).
let private smartCheck (key: string) (maxAge: float) (read: unit -> Async<unit>) =
    let stale =
        match smartCheckedAt.TryGetValue key with
        | true, at -> (DateTime.Now - at).TotalSeconds >= maxAge
        | _ -> true

    if stale && not(smartInFlight.Contains key) then
        smartInFlight.Add key |> ignore

        async {
            do! read()
            smartCheckedAt[key] <- DateTime.Now
            smartInFlight.Remove key |> ignore
        }
        |> Async.StartImmediate

/// The washer on a Smart Panel: a key while a cycle runs, a dial strip (with the Drain/Spin
/// suggestion) in its last minutes, while Drain/Spin runs and once it is done.
let mutable private smartWasherDial = false

/// When the washer was first seen done: it stays on a panel for smartWasherDoneHours.
let mutable private smartWasherDoneSince = DateTime.MinValue
let private smartWasherDoneHours = 3.0

/// The washer needs a panel (see smartWasherDial for where). Only once a Washer action has
/// been set up somewhere.
let private smartWasherLive(state: PluginInnerState) =
    if smartSources.Keys |> Seq.exists(fun k -> k.StartsWith "washer:") then
        let url = washerUrl state (smartSetting "washer")
        washerRefresh state url false

        match washerStatus url with
        | Some(Ok s) when s.Connected ->
            let phase = Washer.phase s

            if phase = "done" then
                if smartWasherDoneSince = DateTime.MinValue then
                    smartWasherDoneSince <- DateTime.Now
            else
                smartWasherDoneSince <- DateTime.MinValue

            smartWasherDial <- phase = "ending" || phase = "drain" || phase = "done"

            match phase with
            | "running"
            | "paused"
            | "ending"
            | "drain" -> true
            | "done" -> (DateTime.Now - smartWasherDoneSince).TotalHours < smartWasherDoneHours
            | _ -> false
        | _ -> false
    else
        false

/// The mains is on, or there is no Power switch to tell.
let private smartMainsOn(state: PluginInnerState) =
    sharedScene state
    |> Option.bind(fun cfg -> SceneStatus.isOn state.characteristics cfg.SupplyId)
    |> Option.defaultValue true

/// What needs a Smart Panel now, most important first.
let private smartLive(state: PluginInnerState) =
    let now = DateTime.Now
    let maxAge = max 5.0 (float state.updateInterval - 0.5)
    let cfg = sharedScene state

    let on id =
        SceneStatus.isOn state.characteristics id

    // A power cut (the power switch off for 10 s, not a brief blip): the inverter circuit,
    // until 30 s after the power is back.
    if cfg |> Option.exists(fun c -> on c.SupplyId = Some false) then
        if smartSupplyOffSince = DateTime.MinValue then
            smartSupplyOffSince <- now

        if (now - smartSupplyOffSince).TotalSeconds >= 10.0 then
            smartInverterUntil <- now.AddSeconds smartEventSeconds
    else
        smartSupplyOffSince <- DateTime.MinValue

    // Now Playing: read in the background only while no Now Playing is on screen (then its
    // own reads keep the answer fresh).
    let npUrl = Domain.helperBase state.globals (smartSetting "nowplaying")

    if npUrl <> "" && state.nowPlaying.IsEmpty then
        smartCheck ("np|" + npUrl) maxAge (fun () ->
            async {
                let! info = NowPlaying.fetchInfo npUrl |> Async.AwaitPromise
                npInfos[npUrl] <- info
            })

    let npState =
        match npInfos.TryGetValue npUrl with
        | true, info -> npStateOf info
        | _ -> ""

    if npState = "playing" then
        smartLastPlaying <- now

    // The Apple TV still reports something (a title, or playing / paused), as Now Playing shows
    // it, not "Nothing playing": once Now Playing has given up its dial, a single key keeps it.
    smartNpMusic <- npMusicAt npUrl

    smartNpMedia <-
        match npInfos.TryGetValue npUrl with
        | true, info -> npHasMedia info
        | _ -> false

    let playing =
        npState = "playing"
        || npState <> ""
           && (now - smartLastPlaying).TotalSeconds < smartPausedSeconds

    // TV Status: the TV is on (the same /tv answer TV Status and Now Playing use).
    let tvSetting = smartSetting "tvstatus"
    let tvUrl = Domain.helperBase state.globals tvSetting

    if tvUrl <> "" then
        let stale =
            match tvStatusResults.TryGetValue tvUrl with
            | true, (_, at) -> (now - at).TotalSeconds >= maxAge
            | _ -> true

        if stale && not(tvStatusInFlight.Contains tvUrl) then
            tvStatusInFlight.Add tvUrl |> ignore

            async {
                let! result = TvStatus.fetch tvUrl
                tvStatusResults[tvUrl] <- (result, DateTime.Now)
                tvStatusInFlight.Remove tvUrl |> ignore
            }
            |> Async.StartImmediate

    let tv =
        match tvStatusResults.TryGetValue tvUrl with
        | true, (Ok tvs, _) -> TvStatus.pick tvs tvSetting.StatusTv
        | _ -> None

    let tvOn = tv |> Option.exists(fun tv -> tv.On)

    // What a lone Smart Panel shows TV Status for: a change of input, app, sound output or a
    // badge (dynamic range, Game Optimizer, tone mapping). The TV coming on counts.
    match tv with
    | Some t ->
        let text(o: string option) =
            o |> Option.defaultValue ""

        // Any change TV Status shows: on / off, the screen off, input, app, sound, picture
        // badges and mode, mute and volume.
        let key =
            String.concat "|" [
                string t.On
                string t.ScreenOff
                text t.PictureMode
                text t.EArc
                text t.Input
                text t.AtvApp
                text t.SoundOutput
                text t.DynamicRange
                (match t.GameOptimizer with
                 | Some g -> string g
                 | None -> "")
                text t.ToneMapping
                // Last, mute and the volume (Now Playing shows both). With eARC on the TV's volume stays put: the volume fan picked in TV Status
                // (its rotation speed; else Now Playing's) instead.
                (let volumeFan =
                    tvSetting.StatusVolumeId
                    |> Option.orElse (smartSetting "nowplaying").AccessoryId

                 noteVolumeFan volumeFan

                 let atvVolume =
                     volumeFan
                     |> Option.bind(fun id -> Climate.number state.characteristics id "RotationSpeed")

                 atvVolume |> Option.iter(fun v -> smartAtvVolume <- string(int v))

                 string t.Muted
                 + ":"
                 + match t.EArc, t.Volume with
                   | Some "on", _ -> "atv" + smartAtvVolume // the last known (a read may miss it)
                   | _, Some v -> string(int v)
                   | _ -> "")
            ]

        if key <> smartTvKey then
            let rest(k: string) =
                match k.LastIndexOf '|' with
                | -1 -> k
                | i -> k.Substring(0, i)

            smartTvVolumeOnly <- smartTvKey <> "" && rest key = rest smartTvKey
            smartTvKey <- key
            smartTvChangedAt <- now
    | None -> ()

    // The layout for what is on: the TV off or its screen off with something playing → Now
    // Playing (whatever the input); on the Apple TV's input, Apple Music playing → Album art,
    // anything else playing (video) → Now Playing; another input: Apple Music playing → Album
    // art, else Auto.
    let darkInfo =
        match npInfos.TryGetValue npUrl with
        | true, info -> info
        | _ -> null

    let darkPlaying() =
        smartNotPlayingSince <- DateTime.MinValue
        smartWantApp <- "screen off " + npAppOf darkInfo
        smartWantLayout <- "full"
        smartWantKey <- "full|dark|" + npAppOf darkInfo

    match tv with
    | None when npStateOf darkInfo = "playing" -> darkPlaying()
    | None -> ()
    | Some tv ->
        let input = if tv.On then tv.Input |> Option.defaultValue "" else "off"

        if input <> smartTvInput then
            smartTvInput <- input
            smartTvInputSince <- now

        if (not tv.On || tv.ScreenOff) && npStateOf darkInfo = "playing" then
            darkPlaying()
        elif (now - smartTvInputSince).TotalSeconds >= 5.0 then
            let atvInput =
                match tvSetting.StatusAtvInput with
                | Some "none" -> None
                | Some id -> Some id
                | None ->
                    let named =
                        tvSetting.StatusInputNames
                        |> Option.defaultValue [||]
                        |> Array.tryFind(fun n -> n.Name.ToLower().Contains "apple tv")
                        |> Option.map(fun n -> n.Id)

                    named
                    |> Option.orElse(
                        tv.Inputs
                        |> Array.tryFind(fun i -> i.Label.ToLower().Contains "apple tv")
                        |> Option.map(fun i -> i.Id)
                    )

            let otherApp = (npAppOf darkInfo).ToLower()

            let otherMusic =
                otherApp.Contains "tvmusic"
                || otherApp.Contains "com.apple.music"
                || otherApp.EndsWith "|music"
                || otherApp.Contains "apple music"

            if
                (atvInput.IsNone || Some input <> atvInput)
                && npStateOf darkInfo = "playing"
                && otherMusic
            then
                // Another input (the Mac) with Apple Music playing on the Apple TV (heard, not
                // seen): Album art all the same; video there stays Auto (it is not on screen).
                smartNotPlayingSince <- DateTime.MinValue
                smartWantApp <- $"input {input} ({otherApp})"
                smartWantLayout <- "album"
                smartWantKey <- "album|" + input + "|" + otherApp
            elif
                (atvInput.IsNone || Some input <> atvInput)
                && smartWantLayout = "album"
            then
                // The music stopped on another input: back to Auto after 30 s, as on the Apple TV's.
                if smartNotPlayingSince = DateTime.MinValue then
                    smartNotPlayingSince <- now

                if (now - smartNotPlayingSince).TotalSeconds >= 30.0 then
                    smartWantLayout <- "auto"
                    smartWantKey <- "auto|" + input
            elif atvInput.IsNone || Some input <> atvInput then
                smartWantApp <- $"input {input} ({npStateOf darkInfo})"
                smartWantLayout <- "auto"
                smartWantKey <- "auto|" + input
            else
                // The Apple TV's app, from the TV Status answer (Now Playing's as a fallback).
                let info =
                    match npInfos.TryGetValue npUrl with
                    | true, info -> info
                    | _ -> null

                let state = npStateOf info

                // The app playing (Now Playing's, while it plays), else the Apple TV's open app.
                let app =
                    let fromNp = npAppOf info

                    if state = "playing" && fromNp <> "|" then
                        fromNp
                    else
                        match tv.AtvAppId, tv.AtvApp with
                        | None, None -> fromNp
                        | id, name ->
                            ((id |> Option.defaultValue "")
                             + "|"
                             + (name |> Option.defaultValue ""))
                                .ToLower()

                smartWantApp <- app

                let music =
                    app.Contains "tvmusic"
                    || app.Contains "com.apple.music"
                    || app.EndsWith "|music"
                    || app.Contains "apple music"

                if state = "playing" then
                    smartNotPlayingSince <- DateTime.MinValue
                    // Video: the Now Playing layout (cover, skip and track keys over the keys).
                    smartWantLayout <- if music then "album" else "full"
                    smartWantKey <- smartWantLayout + "|" + app
                else
                    if smartNotPlayingSince = DateTime.MinValue then
                        smartNotPlayingSince <- now

                    // Nothing playing for 30 s: back to Auto (once; a layout picked with the
                    // layout key then stays). The next start switches the layout again, even
                    // for the same app.
                    if (now - smartNotPlayingSince).TotalSeconds >= 30.0 then
                        smartWantLayout <- "auto"
                        smartWantKey <- "auto|idle"

    // The scene: any scene switch, Movie Mode or the scene logic changing.
    let sceneLive =
        match cfg with
        | Some c ->
            let ids = [
                for s in c.Scenes do
                    Some s.Id
                c.Movie |> Option.map(fun m -> m.Id)
                c.SetId
                c.ExecutingId
                c.TriggerId
            ]

            // Anything else the scene screen shows: power, bedroom, sleep, wake-up, Work from
            // Home, monitor priority, Auto On, day / night (not set up: no part in it).
            let shown = [
                c.SupplyId
                c.BedroomOffId
                c.SleepId
                c.WakeId
                c.WfhId
                c.MonitorId
                c.DayId
                c.NightId
            ]

            let stateOf(id: string option) =
                match on id with
                | Some true -> "1"
                | Some false -> "0"
                | None -> "-"

            let seen =
                (ids |> List.map stateOf |> String.concat "")
                + "|"
                + (shown
                   |> List.filter Option.isSome
                   |> List.map stateOf
                   |> String.concat "")
                + "|"
                + SceneStatus.autoOnOf state.characteristics c

            // Not the first full reading after a start (states still loading).
            if
                smartSceneSeen <> ""
                && not(smartSceneSeen.Contains "-")
                && not(seen.Contains "-")
                && seen <> smartSceneSeen
            then
                smartSceneUntil <- now.AddSeconds smartEventSeconds

            smartSceneSeen <- seen
            now < smartSceneUntil
        | None -> false

    // Air: PM over 60 until it is below 30 again (as on the purifier strip).
    let airLive =
        match
            purifierLayoutFor state (smartSetting "purifier")
            |> Option.bind(Purifier.pmHigh state.characteristics)
        with
        | Some pm when pm > purifierPmHigh ->
            smartAirHigh <- true
            true
        | Some pm when pm < purifierPmClear ->
            smartAirHigh <- false
            false
        | Some _ -> smartAirHigh
        | None -> false

    // Sensors: motion starting (or a later last motion) or a door opening.
    let sensorsLive =
        let setting = smartSetting "sensors"

        match setting.SensorList with
        | Some picked when picked.Length > 0 ->
            let url = Domain.helperBase state.globals setting
            let key = $"sensors|{url}"

            if url <> "" then
                let stale =
                    match sensorResults.TryGetValue key with
                    | true, (_, at) -> (now - at).TotalSeconds >= maxAge
                    | _ -> true

                if stale && not(energyInFlight.Contains key) then
                    energyInFlight.Add key |> ignore
                    energyStarted[key] <- DateTime.Now

                    async {
                        let! result = Sensors.fetch url false
                        sensorResults[key] <- (result, DateTime.Now)
                        energyInFlight.Remove key |> ignore
                    }
                    |> Async.StartImmediate

            match sensorResults.TryGetValue key with
            | true, (Ok sensors, _) ->
                let ids = picked |> Array.map(fun p -> p.Id) |> set
                let mine = sensors |> Array.filter(fun s -> ids.Contains s.Id && s.Online)

                let active =
                    mine
                    |> Array.filter(fun s -> s.Motion = Some true || s.Open = Some true)
                    |> Array.map(fun s -> s.Id)
                    |> Array.sort

                let latest = mine |> Array.choose(fun s -> s.LastMotion) |> Array.fold max 0.0
                let seen = String.Join(",", active) + "|" + string(int latest)

                if smartSensorsSeen <> "" && seen <> smartSensorsSeen then
                    let parts = smartSensorsSeen.Split '|'
                    let activeBefore = parts[0].Split ','

                    let latestBefore =
                        match Double.TryParse(parts[1]) with
                        | true, v -> v
                        | _ -> 0.0

                    if
                        active |> Array.exists(fun a -> not(Array.contains a activeBefore))
                        || float(int latest) > latestBefore
                    then
                        smartSensorsUntil <- now.AddSeconds smartEventSeconds

                smartSensorsSeen <- seen

                // Warm or hot, as the Sensors panel rates it: suggest the AC.
                smartHot <-
                    mine
                    |> Array.exists(fun s ->
                        match s.Temp with
                        | Some t ->
                            let label, _ = Sensors.comfort (s.Unit = "fahrenheit") t s.Humidity
                            label = "Warm" || label = "Hot"
                        | None -> false)
            | _ -> ()

            now < smartSensorsUntil
        | _ -> false

    // The plugs the helper reads, every 5 minutes.
    let plugsUrl = Domain.helperBase state.globals Domain.emptyActionSetting

    if plugsUrl <> "" then
        smartCheck ("plugs|" + plugsUrl) 300.0 (fun () ->
            async {
                match! Energy.fetchPowerDevices plugsUrl false with
                | Ok devices -> smartPlugs <- devices |> Array.map(fun d -> d.Id, d.Name)
                | Error _ -> ()
            })

    // Warm room, AC off: suggest the AC (kept 30 s after, e.g. once it is turned on).
    if smartFirstAc = "" then
        match state.acLayouts |> Map.toList |> List.tryHead with
        | Some(id, _) -> smartFirstAc <- id
        | None -> ()

    let acSetting =
        match smartSourceFor true "ac" with
        | Some(_, settings) -> Domain.tryParse<Domain.ActionSetting> settings
        | None -> None

    match acSetting |> Option.bind(acLayoutFor state) with
    | Some layout ->
        let view = Climate.view state.characteristics layout

        if smartHot && not view.IsOn then
            smartAcUntil <- now.AddSeconds smartEventSeconds
    | None -> ()

    // The plugs in the circuit totals: which draw power (read in the background, like the
    // Energy meters' own reads).
    let meterUrl = Domain.helperBase state.globals Domain.emptyActionSetting

    if meterUrl <> "" then
        let mutable active = Set.empty
        let mutable onMeters = Set.empty

        // An Energy meter's own Smart Panel mark replaces the 200 W one (e.g. 5 W: "while on").
        let marks =
            smartSources
            |> Seq.choose(fun (KeyValue(key, (_, settings))) ->
                if key.StartsWith "meter:" then
                    Domain.tryParse<Domain.ActionSetting> settings
                    |> Option.bind(fun st ->
                        match st.PowerDevice, st.SmartAbove with
                        | Some id, Some mark -> Some(id, mark)
                        | _ -> None)
                else
                    None)
            |> Map.ofSeq

        for id in smartTotalsPlugs() do
            let query = $"device={Uri.EscapeDataString id}"
            let key = $"{meterUrl}|{query}"

            let stale =
                match energyResults.TryGetValue key with
                | true, (_, at) -> (now - at).TotalSeconds >= maxAge
                | _ -> true

            if stale && not(energyInFlight.Contains key) then
                energyInFlight.Add key |> ignore
                energyStarted[key] <- DateTime.Now

                async {
                    let! result = Energy.fetchPower meterUrl query
                    energyResults[key] <- (result, DateTime.Now)
                    energyInFlight.Remove key |> ignore
                }
                |> Async.StartImmediate

            match energyResults.TryGetValue key with
            | true, (Energy.Readings power, _) when
                power.Watts
                |> Option.exists(fun w -> w > (marks |> Map.tryFind id |> Option.defaultValue 200.0))
                ->
                smartMeterSeen[id] <- now
            | _ -> ()

            match energyResults.TryGetValue key with
            | true, (Energy.Readings power, _) when power.Watts |> Option.exists(fun w -> w > 2.0) ->
                onMeters <- onMeters.Add("meter:" + id)
            | _ -> ()

            match smartMeterSeen.TryGetValue id with
            | true, at when (now - at).TotalSeconds < smartEventSeconds -> active <- active.Add("meter:" + id)
            | _ -> ()

        smartActiveMeters <- active
        smartOnMeters <- onMeters

        // The two totals from their plugs' latest readings.
        let totalOf(prefix: string) =
            smartSources
            |> Seq.tryFind(fun (KeyValue(key, _)) -> key.StartsWith prefix)
            |> Option.bind(fun (KeyValue(_, (_, settings))) -> Domain.tryParse<Domain.ActionSetting> settings)
            |> Option.bind(fun st -> st.PowerDeviceList)
            |> Option.map(fun plugs ->
                plugs
                |> Array.sumBy(fun plug ->
                    match energyResults.TryGetValue $"{meterUrl}|device={Uri.EscapeDataString plug.Id}" with
                    | true, (Energy.Readings power, _) -> power.Watts |> Option.defaultValue 0.0
                    | _ -> 0.0))

        smartTotalKind <-
            match totalOf "inverter:", totalOf "power:" with
            | Some inv, Some pow when pow > inv -> "power"
            | Some _, _ -> "inverter"
            | None, Some _ -> "power"
            | None, None -> "inverter"

    // Energy meters with a Smart Panel mark: the busiest one above it (one key). It stays
    // while above 80 % of the mark for 30 s after it was last above it.
    let meterLive =
        smartSources
        |> Seq.choose(fun (KeyValue(key, (_, settings))) ->
            if key.StartsWith "meter:" then
                Some(key.Substring(0, key.LastIndexOf ':'), settings)
            else
                None)
        |> Seq.distinctBy fst
        |> Seq.choose(fun (kind, settings) ->
            match Domain.tryParse<Domain.ActionSetting> settings with
            | Some({
                       SmartAbove = Some mark
                       PowerDevice = Some device
                   } as setting) ->
                let url = Domain.helperBase state.globals setting
                let key = $"{url}|device={Uri.EscapeDataString device}"

                let stale =
                    match energyResults.TryGetValue key with
                    | true, (_, at) -> (now - at).TotalSeconds >= maxAge
                    | _ -> true

                if url <> "" && stale && not(energyInFlight.Contains key) then
                    energyInFlight.Add key |> ignore
                    energyStarted[key] <- DateTime.Now

                    async {
                        let! result = Energy.fetchPower url $"device={Uri.EscapeDataString device}"
                        energyResults[key] <- (result, DateTime.Now)
                        energyInFlight.Remove key |> ignore
                    }
                    |> Async.StartImmediate

                let watts =
                    match energyResults.TryGetValue key with
                    | true, (Energy.Readings power, _) -> power.Watts |> Option.defaultValue 0.0
                    | _ -> 0.0

                if watts > mark then
                    smartMeterUntil[kind] <- now.AddSeconds smartEventSeconds

                let shown =
                    watts > mark
                    || (watts > mark * 0.8
                        && (match smartMeterUntil.TryGetValue kind with
                            | true, until -> until > now
                            | _ -> false))

                if shown then Some(kind, watts) else None
            | _ -> None)
        |> Seq.sortByDescending snd
        |> Seq.tryHead
        |> Option.map fst

    let washerLive = smartWasherLive state

    [
        if now < smartInverterUntil then
            "inverter"
        if playing then
            "nowplaying"
        if tvOn then
            "tvstatus"
        // A session waits for you: ahead of the plugs (in a power cut behind the supply).
        if claudeWaiting() && smartMainsOn state then
            "claude"
        if washerLive then
            "washer"
        if sceneLive then
            "scene"
        if airLive then
            "purifier"
        if sensorsLive then
            "sensors"
        // Just sprayed: ahead of the plugs.
        if freshNews() && freshForSmartPanel() then
            "freshener"
        match meterLive with
        | Some kind -> kind
        | None -> ()
        if now < smartAcUntil then
            "ac"
    ]

/// The layouts the layout key steps through: Now Playing on a dial strip (Auto), as cover art
/// over 2 x 2 keys (Album art) or over all the keys with skip and track keys (Now Playing),
/// or the scene controls on the keys (Controls).
let private smartLayouts = [|
    "auto", "Auto"
    "album", "Album art"
    "full", "Now Playing"
    "controls", "Controls"
|]

let mutable private smartLayout = 0

/// An assignment is due shortly (panels appearing on a page change).
let mutable private smartSoon = false

/// What was live at the last assignment (for the log).
let mutable private smartLastLive: string list = []

/// Kinds a dial shows (controls first), and kinds a key shows (readings).
let private smartDialKinds =
    set [
        "supply"
        "purifierair"
        "motion"
        "doors"
        "nowplaying"
        "tvstatus"
        "scene"
        "purifier"
        "washer"
        "ac"
        "airquality"
        "sensors"
        "power"
        "inverter"
    ]

let private smartKeySuits(kind: string) =
    match kind with
    | "purifierair"
    | "scene"
    | "airquality"
    | "nowplaying" -> false
    | _ -> true

let private smartSuits (p: SmartPanelInfo) (kind: string) =
    if p.IsEncoder then
        smartDialKinds.Contains kind
    else
        smartKeySuits kind

/// Where a live thing goes first: controls on a dial, readings on a key.
let private smartPrefersDial(kind: string) =
    kind = "nowplaying"
    || kind = "tvstatus"
    || kind = "purifier"
    || kind = "scene"
    || kind = "ac"
    || (kind = "washer" && smartWasherDial)

/// The Sensor Readouts and Energy meters known, as kinds: the actions seen, then every plug
/// the helper reads.
let private smartReadouts() =
    let seen =
        smartSources.Keys
        |> Seq.filter(fun k -> k.StartsWith "readout:" || k.StartsWith "meter:")
        |> Seq.map(fun k -> k.Substring(0, k.LastIndexOf ':'))
        |> Seq.distinct
        |> Seq.sort
        |> List.ofSeq

    let plugs =
        smartPlugs
        |> Array.map(fun (id, _) -> "meter:" + id)
        |> Array.filter(fun k -> not(List.contains k seen))
        |> List.ofArray

    // Only plugs drawing power (see smartLive), of those in the circuit totals.
    let shown =
        seen @ plugs
        |> List.filter(fun k -> not(k.StartsWith "meter:") || smartActiveMeters.Contains k)

    // The Freshener, just sprayed, takes a plug's key: the last plug gives way (it is still among
    // the last fallbacks, so it comes back where a key is spare).
    match shown |> List.tryFindBack(fun k -> k.StartsWith "meter:") with
    | Some plug when freshNews() && freshForSmartPanel() -> shown |> List.filter(fun k -> k <> plug)
    | _ -> shown

/// The scene is shown on the page (set while assigning, before the keys fall back).
let mutable private smartSceneShown = false

/// The scene status is on one of the dials (the scene dial): the scene key only last.
let mutable private smartSceneOnDial = false

/// What idle panels fall back to, in order. Now Playing and TV Status only when picked: they
/// give up their slot when nothing plays or the TV is off.
let private smartFallback (state: PluginInnerState) (isEncoder: bool) =
    // One scene key (not a key per scene) and Movie Mode.
    let controls = [ "scenekey"; "movie" ]

    if isEncoder then
        // A dial strip is never empty: everything a dial can show, the AC last (off, it shows
        // its main-power warning).
        let otherTotal = if smartTotalKind = "inverter" then "power" else "inverter"

        // Then copies of what is there, held on another page or panel: the purifier's air
        // page, the sensors' motion, power supply and door panels.
        // The circuit totals only during a power cut (see smartAssign).
        // Now Playing and TV Status only while live (see dialFirst).
        // The purifier off: near the end (temperature and humidity, the scene before it).
        let purifierOn =
            purifierLayoutFor state (smartSetting "purifier")
            |> Option.exists(Purifier.isOn state.characteristics)

        [
            if purifierOn then
                "purifier"
            "scene"
            "sensors"
            "airquality"
            smartTotalKind
            "supply"
            if purifierOn then
                "purifierair"
            "motion"
            otherTotal
            "doors"
            if not purifierOn then
                "purifier"
            "ac"
        ]
    else
        // Keys: readings (one total; plugs only over 200 W or their own mark), then the scene
        // controls; in the Controls layout the scene controls first.
        let readings = [
            smartTotalKind
            yield! smartReadouts()
            "sensors"
            "motion"
            "purifier"
            "aqi:0"
            "aqi:1"
            "aqi:2"
            // Claude Code working or waiting: ahead of the filter and the mains key.
            if smartMainsOn state then
                "claude"
            "aqi:3"
            // The humidity as a key of its own: a reading for a spare key, before the scene
            // key (the scene shown twice) or a plug that is off.
            "humidity"
        ]

        // The door status (all closed, or which are open) when there is nothing else.
        // Never an empty key: then the plugs drawing power (never an off one), the other
        // circuit total (not in a power cut), the bedroom and a key per scene (scene buttons only
        // when the scene is not shown, see smartAssign).
        let scenes =
            [
                for id, _ in smartPlugs do
                    if smartOnMeters.Contains("meter:" + id) then
                        "meter:" + id
                if smartTotalKind = "inverter" then "power" else "inverter"
            ]
            @ (match sharedScene state with
               | Some cfg -> "bedroom" :: [ for s in cfg.Scenes -> "scene:" + s.Id ]
               | None -> [])

        // The scene status on a dial (or a scene status key): the scene key and Movie Mode only
        // where space is left (the scene key never beside a scene dial, see smartAssign). No scene status on the dials: the scene key first, so the scene
        // is always on the page.
        if smartSceneOnDial || smartSceneShown then
            readings
            @ [ "doors"; "supply"; "tvstatus" ]
            @ scenes
            @ controls
            @ [ "freshener"; "claude" ]
        elif fst smartLayouts[smartLayout] = "controls" then
            controls
            @ readings
            @ [ "doors"; "supply"; "tvstatus" ]
            @ scenes
            @ [ "freshener"; "claude" ]
        else
            "scenekey" :: readings
            @ [ "movie"; "doors"; "supply"; "tvstatus" ]
            @ scenes
            @ [ "freshener"; "claude" ]

/// Now Playing over the keys (Album art, Now Playing layouts): the cover over a 2 x 2 block
/// of Smart Panel keys, and in Now Playing also skip and track keys on the others.
let private smartNowPlayingKeys(panels: SmartPanelInfo list) =
    let layout = fst smartLayouts[smartLayout]

    if layout <> "album" && layout <> "full" then
        []
    else
        let at =
            panels
            |> List.filter(fun p -> not p.IsEncoder)
            |> List.choose(fun p -> p.Coordinates |> Option.map(fun c -> (c.column, c.row), p))
            |> Map.ofList

        let block =
            [ 0; 1; 2 ]
            |> List.tryFind(fun c ->
                [ c, 0; c + 1, 0; c, 1; c + 1, 1 ]
                |> List.forall(fun pos -> at.ContainsKey pos))

        match block with
        | None -> []
        | Some c ->
            let cover = [
                at[(c, 0)], "np:tl"
                at[(c + 1, 0)], "np:tr"
                at[(c, 1)], "np:bl"
                at[(c + 1, 1)], "np:br"
            ]

            let coverKeys = cover |> List.map(fun (p, _) -> p.Context) |> set

            let buttons =
                if layout = "full" then
                    let others =
                        at
                        |> Map.toList
                        |> List.sortBy(fun ((col, row), _) -> row, col)
                        |> List.map snd
                        |> List.filter(fun p -> not(coverKeys.Contains p.Context))

                    List.zip
                        (others |> List.truncate 4)
                        ((if smartNpMusic then
                              [ "np:skip_backward"; "np:skip_forward"; "np:previous"; "np:next" ]
                          else
                              [ "np:skip_backward"; "np:skip_forward" ])
                         |> List.truncate(min 4 others.Length))
                else
                    []

            cover @ buttons

/// What each Smart Panel should show ("" for nothing; "switch" for the layout key). The most
/// important things go to the lowest slots, controls to dials and readings to keys; a panel
/// already showing one of them keeps it (no shuffling); a panel touched in the last 10 s keeps
/// what it shows; no two show the same thing.
/// The Smart Panels acting as the layout key now (set to it, and not alone on their page).
let private smartSwitches = System.Collections.Generic.HashSet<string>()

let private smartAssign(state: PluginInnerState) =
    let now = DateTime.Now

    let all =
        smartPanels.Values
        |> Seq.sortBy(fun p -> p.Slot, p.Context)
        |> List.ofSeq

    // A layout key alone on its page has nothing to switch: it shows things like any panel.
    let switches, panels =
        if all.Length = 1 then
            [], all
        else
            all |> List.partition(fun p -> p.Idle = "switch")

    smartSwitches.Clear()

    for p in switches do
        smartSwitches.Add p.Context |> ignore

    let cfg = sharedScene state

    let result = System.Collections.Generic.Dictionary<string, string>()
    let used = System.Collections.Generic.HashSet<string>()

    // What a panel shows on screen: two panels never show the same thing, whatever the kinds.
    let shows = System.Collections.Generic.HashSet<string>()

    let showsOf (isEncoder: bool) (kind: string) =
        match kind with
        // The scene status: the Sensors scene panel, the scene key; the scene dial at rest
        // shows the sensor status.
        | "scenepanel" -> [ "scenestatus" ]
        // The scene key: never beside the scene dial (see available).
        | "scenekey" -> [ "scenekey"; "scenestatuskey" ]
        | "scene" when isEncoder -> [ "scene"; "scenestatus" ]
        | "scene" -> [ "scenestatus" ]
        // The purifier's air rating: its main key, its first info page. A dial's home screen
        // shows the rating, PM2.5 and PM10 too (not the filter), so no PM key beside it.
        | "purifier" when isEncoder -> [ "purifier"; "airrating"; "aqi:1"; "aqi:2" ]
        | "airquality" when isEncoder -> [ "airquality"; "airrating"; "aqi:1" ]
        | "purifier" -> [ "airrating" ]
        | "aqi:0" -> [ "airrating" ]
        // One total.
        | "inverter"
        | "power" -> [ "total" ]
        // The doors panel is the door part of the sensor status (open doors show there too).
        | "doors" -> [ "doors"; "sensors" ]
        // Motion shows on the sensor status too (as a motion alert): never both.
        | "motion" -> [ "motion"; "sensors" ]
        // A sensors dial shows the humidity large (see available: no humidity key beside it).
        | "sensors" when isEncoder -> [ "sensors"; "sensorsdial" ]
        | k -> [ k ]

    // A power cut: a circuit total may take a dial (otherwise dials go to controls).
    let powerOut = ref false

    // In a power cut the sockets are off: no plug readings, no Power Circuit total.
    let deadInCut(kind: string) =
        powerOut.Value && (kind = "power" || kind.StartsWith "meter:")

    // With the scene shown on the page (the scene dial, a scene status key), no Bedroom or
    // per-scene buttons, in every layout; the scene key and Movie Mode only where space is
    // left (last in the key fallback, see smartSceneShown).
    let sceneButton(kind: string) =
        kind = "bedroom" || kind.StartsWith "scene:"

    let noSceneButtons() =
        shows.Contains "scenestatus"
        || shows.Contains "scene"
        || shows.Contains "scenestatuskey"

    let available (p: SmartPanelInfo) (kind: string) =
        not(showsOf p.IsEncoder kind |> List.exists shows.Contains)
        && not(deadInCut kind)
        && not(sceneButton kind && noSceneButtons())
        // The scene key: never beside a scene dial (the strip shows the scene already).
        && not(kind = "scenekey" && not p.IsEncoder && shows.Contains "scene")
        // The humidity key: not beside a sensors dial, which shows it already (dials are
        // given first, so the dial wins); a plug drawing power takes the key instead.
        && not(kind = "humidity" && shows.Contains "sensorsdial")
        // The washer: a key while the cycle runs; a dial only for its last minutes, Drain/Spin
        // and once done.
        && not(kind = "washer" && p.IsEncoder && not smartWasherDial)
        && not(
            p.IsEncoder
            && (kind = "inverter" || kind = "power")
            && not powerOut.Value
        )
        && smartSuits p kind
        && (smartSourceFor p.IsEncoder kind).IsSome
        && (match kind with
            | "scene" -> cfg.IsSome
            | "bedroom" -> cfg |> Option.exists(fun c -> c.BedroomOffId.IsSome)
            | "movie" -> cfg |> Option.exists(fun c -> c.Movie.IsSome)
            // Filter life: a hidden page of the purifier, so a spare key may show it.
            | "aqi:3" -> true
            | "scenekey" -> cfg.IsSome
            | "freshener" -> freshForSmartPanel()
            | "claude" -> claudeBusy()
            | k when k.StartsWith "scene:" -> cfg.IsSome
            | _ -> true)

    let live = smartLive state
    smartLastLive <- live
    powerOut.Value <- List.contains "inverter" live

    // The layout the TV and Now Playing call for, when that changes.
    // It counts once it has held for 2.5 s (a start, not a skip through apps).
    if smartWantKey <> smartWantSeen then
        smartWantSeen <- smartWantKey
        smartWantSince <- DateTime.Now

    if smartWantKey = "" then
        smartAppliedWant <- ""

    if
        smartWantKey <> ""
        && smartWantKey <> smartAppliedWant
        && (DateTime.Now - smartWantSince).TotalSeconds >= 2.5
    then
        smartAppliedWant <- smartWantKey

        match
            smartLayouts
            |> Array.tryFindIndex(fun (id, _) -> id = smartWantLayout)
        with
        | Some i when i <> smartLayout ->
            smartLayout <- i
            smartLayoutAt <- DateTime.Now
        | _ -> ()

    // News, for a lone Smart Panel: something coming live, a scene or sensor event (again), a
    // change on the TV.
    for k in live do
        if not(List.contains k smartNewsLive) then
            smartNewsAt[k] <- now

    smartNewsLive <- live
    let sceneMark, sensorsMark, tvMark = smartNewsMarks

    if smartSceneUntil <> sceneMark && smartSceneUntil > now then
        smartNewsAt["scene"] <- now

    if smartSensorsUntil <> sensorsMark && smartSensorsUntil > now then
        smartNewsAt["sensors"] <- now

    // Mute or the volume alone, with Now Playing on screen: it shows those already.
    let volumeOnNowPlaying =
        smartTvVolumeOnly
        && (smartLoneShown = "nowplaying"
            || panels.Length > 1 && List.contains "nowplaying" smartNewsLive)

    if
        smartTvChangedAt <> tvMark
        && List.contains "tvstatus" live
        && not volumeOnNowPlaying
    then
        smartNewsAt["tvstatus"] <- now

    // Alone: flashes on top of what persists. A door opening, motion or a scene change: the
    // sensor panel; a change on the TV: TV Status (30 s with nothing playing); the air going
    // poor: the purifier. 10 s after the last update; the latest wins.
    let playingNow = List.contains "nowplaying" live

    // The air is poor by PM2.5 (the AQI the purifier shows), not PM10.
    let airPoor =
        purifierLayoutFor state (smartSetting "purifier")
        |> Option.bind(Purifier.pm25 state.characteristics)
        |> Option.exists(fun pm -> pm > smartAirKeepPm)

    let flash kind seconds =
        smartFlashKind <- kind
        smartFlashUntil <- now.AddSeconds seconds
        smartFlashAt <- now

    if smartSensorsUntil <> sensorsMark && smartSensorsUntil > now then
        flash "sensors" smartNewsSeconds

    if smartSceneUntil <> sceneMark && smartSceneUntil > now then
        flash "sensors" smartNewsSeconds

    if
        smartTvChangedAt <> tvMark
        && smartTvChangedAt > now.AddSeconds -5.0
        && not volumeOnNowPlaying
    then
        flash "tvstatus" (if playingNow then smartNewsSeconds else 30.0)

    if airPoor && not smartAirWasPoor then
        flash "purifier" smartNewsSeconds

    smartAirWasPoor <- airPoor
    smartNewsMarks <- (smartSceneUntil, smartSensorsUntil, smartTvChangedAt)
    let news: string option = None

    smartLoneNews <- news |> Option.defaultValue ""

    // One or two Smart Panels: only the power cut, Now Playing and TV Status.
    let live =
        if panels.Length = 1 then
            // In a power cut the scene's news (the scene logic answering it) comes first.
            match news with
            | Some k when List.contains "inverter" live -> [ k; "inverter" ]
            | Some k -> [ k ]
            | None -> live |> List.filter(fun k -> k = "inverter" || k = "nowplaying")
        elif panels.Length <= 2 then
            live
            |> List.filter(fun k -> k = "inverter" || k = "nowplaying" || k = "tvstatus")
        else
            live


    let give (p: SmartPanelInfo) kind =
        let what = showsOf p.IsEncoder kind

        if
            kind.StartsWith "np:"
            || kind = "switch"
            || not(what |> List.exists shows.Contains)
        then
            result[p.Context] <- kind
            used.Add kind |> ignore

            if not(kind.StartsWith "np:") && kind <> "switch" then
                for w in what do
                    shows.Add w |> ignore

    for p in switches do
        result[p.Context] <- "switch"

    // Now Playing over the keys, while something plays, or whenever Album art or Now Playing
    // is the layout (picked with the layout key: the last or paused track).
    let npLayout =
        let id = fst smartLayouts[smartLayout]
        (id = "album" || id = "full") && (smartSourceFor false "np:tl").IsSome

    if List.contains "nowplaying" live || npLayout then
        let keys = smartNowPlayingKeys panels

        if not keys.IsEmpty then
            for p, kind in keys do
                give p kind

            // The keys show it: not on a dial too.
            used.Add "nowplaying" |> ignore

    for p in panels do
        if
            not(result.ContainsKey p.Context)
            && p.Current <> ""
            && not(p.Current.StartsWith "np:")
            && not(used.Contains p.Current)
            && (now - p.TouchedAt).TotalSeconds < smartTouchSeconds
        then
            give p p.Current

    let free() =
        panels |> List.filter(fun p -> not(result.ContainsKey p.Context))

    // Now Playing no longer live (its dial given up after the existing timeouts), but the Apple
    // TV still reports media: one key with the cover, until it reports nothing playing. The
    // key it is on already, else the first free key.
    if
        smartNpMedia
        && not(List.contains "nowplaying" live)
        && not(used.Contains "nowplaying")
        && (smartSourceFor false "npkey").IsSome
    then
        let keys = free() |> List.filter(fun p -> not p.IsEncoder)

        match
            keys
            |> List.tryFind(fun p -> p.Current = "npkey")
            |> Option.orElse(List.tryHead keys)
        with
        | Some p ->
            result[p.Context] <- "npkey"
            used.Add "npkey" |> ignore
            used.Add "nowplaying" |> ignore
        | None -> ()

    // Dials first, in this order: a power cut (the inverter total) and the AC when the room is
    // hot; Now Playing while something plays (not when the keys show it); TV Status while the TV
    // is on; then the air purifier and the sensor panel (the scene dial).
    // A dial already showing one of them keeps it.
    let purifierRunning =
        purifierLayoutFor state (smartSetting "purifier")
        |> Option.exists(Purifier.isOn state.characteristics)

    let dialFirst = [
        if List.contains "inverter" live then
            "inverter"
        if List.contains "ac" live then
            "ac"
        if List.contains "nowplaying" live then
            "nowplaying"
        if List.contains "tvstatus" live then
            "tvstatus"
        if List.contains "washer" live && smartWasherDial then
            "washer"
        // The purifier: a dial while it runs; off, the scene takes the dial and the purifier
        // goes to a key.
        if purifierRunning then
            "purifier"
        "scene"
        "sensors"
    ]

    for kind in dialFirst do
        let dials = free() |> List.filter(fun p -> p.IsEncoder && available p kind)

        if not(used.Contains kind) then
            match
                dials
                |> List.tryFind(fun p -> p.Current = kind)
                |> Option.orElse(List.tryHead dials)
            with
            | Some p -> give p kind
            | None -> ()

    let wanted =
        live
        |> List.filter(fun k -> not(used.Contains k))
        |> List.truncate(free().Length)

    // A panel already showing a live thing keeps it, unless a panel of the kind it belongs on
    // (a dial for controls, a key for readings) is free for it.
    for p in free() do
        let belongs =
            p.IsEncoder = smartPrefersDial p.Current
            || not(
                free()
                |> List.exists(fun o ->
                    o.Context <> p.Context
                    && o.IsEncoder = smartPrefersDial p.Current
                    && not(List.contains o.Current wanted)
                    && available o p.Current)
            )

        if
            List.contains p.Current wanted
            && not(used.Contains p.Current)
            && available p p.Current
            && belongs
        then
            give p p.Current

    for kind in wanted do
        if not(used.Contains kind) then
            let suited = free() |> List.filter(fun p -> available p kind)

            let preferred =
                suited
                |> List.tryFind(fun p -> p.IsEncoder = smartPrefersDial kind)
                |> Option.orElse(List.tryHead suited)

            match preferred with
            | Some p -> give p kind
            | None -> ()

    // Idle: a panel's own choice first; then the most useful things for a key or a dial, with
    // panels already showing one of those keeping it.
    for p in free() do
        // A total picked on a panel: the one shown (Inverter Circuit unless Power Circuit is more).
        let idle =
            if p.Idle = "power" || p.Idle = "inverter" then
                smartTotalKind
            // A sensors dial is the scene dial (the sensor status at rest, the switcher on a
            // turn), when there is a scene setup.
            elif p.Idle = "sensors" && p.IsEncoder && cfg.IsSome then
                "scene"
            else
                p.Idle

        if idle <> "auto" && not(used.Contains idle) && available p idle then
            give p idle

    for isEncoder in [ true; false ] do
        smartSceneShown <- noSceneButtons()
        smartSceneOnDial <- shows.Contains "scene"
        let open' = free() |> List.filter(fun p -> p.IsEncoder = isEncoder)

        let desired =
            smartFallback state isEncoder
            |> List.filter(fun k -> not(used.Contains k) && open' |> List.exists(fun p -> available p k))
            |> List.truncate open'.Length

        for p in open' do
            if
                List.contains p.Current desired
                && not(used.Contains p.Current)
                && available p p.Current
            then
                give p p.Current

        for kind in desired do
            if not(used.Contains kind) then
                match
                    free()
                    |> List.tryFind(fun p -> p.IsEncoder = isEncoder && available p kind)
                with
                | Some p -> give p kind
                | None -> ()

    for p in free() do
        match
            smartFallback state p.IsEncoder
            |> List.tryFind(fun k -> not(used.Contains k) && available p k)
        with
        | Some kind -> give p kind
        | None -> ()

        // Nothing else: the other circuit total, rather than an empty key.
        if not(result.ContainsKey p.Context) && not p.IsEncoder then
            let other = if smartTotalKind = "inverter" then "power" else "inverter"

            if
                not(used.Contains other)
                && not(deadInCut other)
                && smartSuits p other
                && (smartSourceFor false other).IsSome
            then
                result[p.Context] <- other
                used.Add other |> ignore

        if not(result.ContainsKey p.Context) then
            result[p.Context] <- ""

    // Keys in groups, in reading order: power, then sensors and air, then the scene controls.
    let controlsFirst = fst smartLayouts[smartLayout] = "controls"

    let groupOf(kind: string) =
        if kind = "inverter" then
            0
        elif kind = "power" then
            1
        elif kind.StartsWith "meter:" then
            2
        elif kind = "supply" then
            3
        elif kind = "washer" then
            4
        elif kind = "freshener" then
            5
        elif kind = "claude" then
            5
        elif kind = "sensors" then
            10
        elif kind = "humidity" then
            10
        elif kind = "scenepanel" then
            11
        elif kind = "motion" then
            12
        elif kind = "doors" then
            12
        elif kind = "purifier" then
            13
        elif kind.StartsWith "aqi:" then
            14 + int(kind.Substring 4) / 10
        elif kind.StartsWith "readout:" then
            15
        elif kind = "tvstatus" then
            20
        // The Controls layout: the scene controls first.
        elif kind = "scenekey" then
            if controlsFirst then -2 else 30
        elif kind = "movie" then
            if controlsFirst then -1 else 31
        elif kind = "" then
            99
        else
            40

    let movable =
        panels
        |> List.filter(fun p ->
            not p.IsEncoder
            && p.Coordinates.IsSome
            && (match result.TryGetValue p.Context with
                | true, k -> not(k.StartsWith "np:") && k <> "switch"
                | _ -> false)
            && (now - p.TouchedAt).TotalSeconds >= smartTouchSeconds)
        |> List.sortBy(fun p -> p.Coordinates.Value.row, p.Coordinates.Value.column)

    let kinds =
        movable
        |> List.map(fun p -> result[p.Context])
        |> List.sortBy(fun k -> groupOf k, k)

    // The air keys (purifier, its readings) together: in one row (side by side), else in a
    // 2 x 2 corner; the last such place, as they come after power and sensors.
    let isAir(k: string) =
        k = "purifier" || k.StartsWith "aqi:"

    let air = kinds |> List.filter isAir
    let rest = kinds |> List.filter(isAir >> not)

    let at(p: SmartPanelInfo) =
        p.Coordinates.Value.row, p.Coordinates.Value.column

    let block =
        if air.Length < 2 then
            None
        else
            let spots = movable |> List.map(fun p -> at p, p) |> Map.ofList

            let rowRuns = [
                for (r, c), _ in Map.toList spots do
                    let run = [ for i in 0 .. air.Length - 1 -> r, c + i ]

                    if run |> List.forall spots.ContainsKey then
                        run
            ]

            let squares =
                if air.Length > 4 then
                    []
                else
                    [
                        for (r, c), _ in Map.toList spots do
                            let sq = [ r, c; r, c + 1; r + 1, c; r + 1, c + 1 ]

                            if sq |> List.forall spots.ContainsKey then
                                sq |> List.truncate air.Length
                    ]

            List.tryLast rowRuns
            |> Option.orElse(List.tryLast squares)
            |> Option.map(List.map(fun pos -> spots[pos]))

    match block with
    | Some airPanels ->
        for p, k in List.zip airPanels air do
            result[p.Context] <- k

        let others = movable |> List.filter(fun p -> not(List.contains p airPanels))

        for p, k in List.zip others rest do
            result[p.Context] <- k
    | None ->
        for p, k in List.zip movable kinds do
            result[p.Context] <- k

    // The same dial order every time: each thing goes back to the dial it first showed on in
    // this layout; new things fill the others, and are remembered there. (Keys follow their
    // groups.)
    let layoutId = fst smartLayouts[smartLayout]
    let settled = (now - smartPanelsChangedAt).TotalSeconds >= 5.0

    for isEncoder in [ true ] do
        let group =
            panels
            |> List.filter(fun p ->
                p.IsEncoder = isEncoder
                && (match result.TryGetValue p.Context with
                    | true, k -> k <> "" && not(k.StartsWith "np:") && k <> "switch"
                    | _ -> false)
                && (now - p.TouchedAt).TotalSeconds >= smartTouchSeconds)
            |> List.sortBy(fun p -> p.Slot)

        let keyOf(kind: string) =
            $"""v2|{layoutId}|{(if isEncoder then "d" else "k")}|{kind}"""

        // Sorted, so the outcome depends only on what is shown, never on where it was last
        // time (no swapping back and forth).
        let kinds = group |> List.map(fun p -> result[p.Context]) |> List.sort
        let placed = System.Collections.Generic.Dictionary<string, string>()

        for kind in kinds do
            match smartOrder.TryGetValue(keyOf kind) with
            | true, slot ->
                match
                    group
                    |> List.tryFind(fun p -> p.Slot = slot && not(placed.ContainsKey p.Context))
                with
                | Some p -> placed[p.Context] <- kind
                | None -> ()
            | _ -> ()

        let placedKinds = placed.Values |> Set.ofSeq
        let rest = kinds |> List.filter(fun k -> not(placedKinds.Contains k))

        // New things: the free panels in slot order.
        let free =
            ResizeArray(group |> List.filter(fun p -> not(placed.ContainsKey p.Context)))

        for kind in rest do
            if not(placed.Values |> Seq.contains kind) && free.Count > 0 then
                placed[free[0].Context] <- kind
                free.RemoveAt 0

        for p in group do
            match placed.TryGetValue p.Context with
            | true, kind ->
                result[p.Context] <- kind

                // Remembered only on a slot no other thing has (in this layout).
                let slotTaken =
                    smartOrder
                    |> Seq.exists(fun (KeyValue(k, slot)) -> slot = p.Slot && k <> keyOf kind && k.StartsWith(keyOf ""))

                if settled && not slotTaken && not(smartOrder.ContainsKey(keyOf kind)) then
                    smartOrder[keyOf kind] <- p.Slot
                    smartOrderAt <- DateTime.Now
                    smartDirty <- true
            | _ -> ()

    // Alone: decided last, over anything else on the page (a Now Playing in a dial stack too).
    // A flash on top; in a power cut the inverter; Now Playing while something plays (taking
    // turns with the purifier's air page while the air is poor); the purifier while the air is poor; else the sensor panel and the purifier in turn.
    match panels with
    | [ p ] ->
        // Now Playing on a lone key too (its cover; a press plays / pauses), and even with a Now
        // Playing elsewhere on the page.
        // Its own choice, whatever an earlier step gave it (nothing else is on the page).
        let can k =
            (k = "nowplaying" || smartSuits p k)
            && not(deadInCut k)
            && (smartSourceFor p.IsEncoder k).IsSome

        let first = int(now.TimeOfDay.TotalSeconds / smartRotateSeconds) % 2

        let choice =
            [
                // A turn while something plays: Now Playing, over a flash too.
                if playingNow && now < smartAirSwapHold then
                    "nowplaying"
                if now < smartFlashUntil then
                    smartFlashKind
                // A power cut: the inverter total; while something plays, it and Now Playing
                // take turns every 10 s.
                if List.contains "inverter" live then
                    if playingNow && int(now.TimeOfDay.TotalSeconds / 10.0) % 2 = 1 then
                        "nowplaying"

                    "inverter"
                // Poor air while something plays: Now Playing and the purifier's air page (PM2.5,
                // PM10) take turns, 30 s each.
                if
                    playingNow
                    && airPoor
                    && now >= smartAirSwapHold
                    && int(now.TimeOfDay.TotalSeconds / smartRotateSeconds) % 2 = 1
                then
                    if p.IsEncoder then "purifierair" else "aqi:1"

                if playingNow then
                    "nowplaying"
                if airPoor then
                    "purifier"
                // Else the sensor panel and the purifier take turns every 30 s.
                if first = 0 then "sensors" else "purifier"
                if first = 0 then "purifier" else "sensors"
                "aqi:0"
            ]
            // On a dial the sensor panel is the scene dial (the sensor status at rest, the scene
            // switcher on a turn), when there is a scene setup.
            |> List.map(fun k ->
                if k = "sensors" && p.IsEncoder && cfg.IsSome then
                    "scene"
                else
                    k)
            |> List.tryFind can

        match choice with
        | Some k -> result[p.Context] <- k
        | None -> ()
    | _ -> ()

    match panels with
    | [ p ] ->
        let shown = result[p.Context]
        smartLoneShown <- shown

        let kind =
            if news.IsNone && shown <> "nowplaying" && shown <> "inverter" then
                "idle"
            else
                shown

        if kind <> smartLoneKind then
            smartLoneKind <- kind
            smartLoneSince <- now
    | _ -> ()

    all |> List.map(fun p -> p, result[p.Context])

let private smartEvent (p: SmartPanelInfo) (action: string) (name: string) : Dto.Event = {
    action = action
    event = name
    context = p.Context
    device = p.Device
    payload = null
}

let private smartPayload (p: SmartPanelInfo) (settings: obj) : Dto.ActionPayload = {
    controller = if p.IsEncoder then "Encoder" else "Keypad"
    isInMultiAction = false
    settings = settings
    coordinates = p.Coordinates
    state = None
}

let private smartDrawPlaceholder (state: PluginInnerState) (p: SmartPanelInfo) =
    let text = "Nothing else\nto show now"

    if p.Placeholder <> text then
        p.Placeholder <- text

        if p.IsEncoder then
            state.replyAgent.Post
            <| PluginCommand.SetFeedback(
                p.Context,
                box {|
                    canvas = smartPlaceholderDial($"Smart Panel {p.Slot}", text)
                |}
            )
        else
            state.replyAgent.Post
            <| PluginCommand.SetImage(
                p.Context,
                {
                    image = smartPlaceholderKey($"Smart {p.Slot}", text)
                    target = None
                    state = None
                }
            )

[<Import("renderSwitch", "../SmartPanelCanvas.js")>]
let private smartSwitchImage(name: string, isEncoder: bool) : string = jsNative

/// The layout key: the layout in use; a press moves to the next.
let private smartDrawSwitch (state: PluginInnerState) (p: SmartPanelInfo) =
    let name = snd smartLayouts[smartLayout]

    if p.Placeholder <> name then
        p.Placeholder <- name
        let image = smartSwitchImage(name, p.IsEncoder)

        if p.IsEncoder then
            state.replyAgent.Post
            <| PluginCommand.SetFeedback(p.Context, box {| canvas = image |})
        else
            state.replyAgent.Post
            <| PluginCommand.SetImage(
                p.Context,
                {
                    image = image
                    target = None
                    state = None
                }
            )

/// Shows another action on a panel: the one there goes away, the new one appears.
let private smartSwap (p: SmartPanelInfo) (action: string) (settings: obj) (post: PluginEvent -> unit) =
    if p.Action <> "" then
        post(PluginEvent.WillDisappear(smartEvent p p.Action "willDisappear", smartPayload p p.Settings))

    p.Action <- action
    p.Settings <- settings
    p.Placeholder <- ""
    post(PluginEvent.WillAppear(smartEvent p action "willAppear", smartPayload p settings))

/// A scene dial showing the sensor status (not touched yet).
let private smartSceneResting(p: SmartPanelInfo) =
    p.IsEncoder
    && p.Current = "scene"
    && p.Action <> Domain.ActionName.SceneController

/// Moves each Smart Panel to what it should show: the old action goes away and the new one
/// appears on the panel (through post, as Stream Deck events).
let mutable private smartLogged = ""

/// Every second: this Stream Deck's Smart Panel state to the helper, and what another Stream
/// Deck changed later back from it (the layout, the lone panel's flash, the slots remembered,
/// the scene / sensor / TV event times), so all of them show the same panels.
let private smartShare(state: PluginInnerState) =
    let url =
        [ "nowplaying"; "tvstatus"; "sensors"; "purifier" ]
        |> List.map(fun kind -> Domain.helperBase state.globals (smartSetting kind))
        |> List.tryFind(fun u -> u <> "")
        |> Option.orElse(
            Some(Domain.helperBase state.globals Domain.emptyActionSetting)
            |> Option.filter(fun u -> u <> "")
        )

    match url with
    | Some url when not smartSyncing && (DateTime.Now - smartSyncedAt).TotalSeconds >= 1.0 ->
        smartSyncing <- true
        smartSyncedAt <- DateTime.Now

        let order = emptyObj()

        for KeyValue(k, slot) in smartOrder do
            setProp order k (box slot)

        // Times every Stream Deck shows the same: the power supply's, and when each scene setup's
        // scene was set. The newest wins in the helper.
        let times = emptyObj()

        match supplyOn with
        | Some on when not supplyGuessed && supplySince > DateTime.MinValue ->
            setProp
                times
                "supply"
                (box {|
                    value = (if on then "on" else "off")
                    since = msOf supplySince
                    extra = supplyLastOutage
                |})
        | _ -> ()

        for key, value, ms in SceneStatus.toShare() do
            setProp
                times
                key
                (box {|
                    value = value
                    since = ms
                    extra = 0.0
                |})

        let mine =
            box {|
                times = times
                layout =
                    box {|
                        value = smartLayout
                        at = msOf smartLayoutAt
                    |}
                flash =
                    box {|
                        kind = smartFlashKind
                        until = msOf smartFlashUntil
                        at = msOf smartFlashAt
                    |}
                order =
                    box {|
                        map = order
                        at = msOf smartOrderAt
                    |}
                marks =
                    box {|
                        scene = msOf smartSceneUntil
                        sensors = msOf smartSensorsUntil
                        tv = msOf smartTvChangedAt
                    |}
            |}

        for key, value, ms in freshToShare state do
            setProp
                times
                key
                (box {|
                    value = value
                    since = ms
                    extra = 0.0
                |})

        async {
            let! shared = smartSyncJs(url, mine) |> Async.AwaitPromise

            if not(isNull shared) then
                let newer (part: obj) (local: DateTime) =
                    not(isNull part)
                    && (match (prop part "at"): obj with
                        | :? float as at -> at > msOf local
                        | _ -> false)

                let layout: obj = (prop shared "layout")

                if newer layout smartLayoutAt then
                    let value: int = (prop layout "value")

                    if value >= 0 && value < smartLayouts.Length then
                        smartLayout <- value

                    smartLayoutAt <- ofEpochMs(prop layout "at")

                let flash: obj = (prop shared "flash")

                if newer flash smartFlashAt then
                    smartFlashKind <- (prop flash "kind")
                    smartFlashUntil <- ofEpochMs(prop flash "until")
                    smartFlashAt <- ofEpochMs(prop flash "at")

                let order: obj = (prop shared "order")

                if newer order smartOrderAt then
                    let map: obj = (prop order "map")
                    smartOrder.Clear()

                    for k in JS.Constructors.Object.keys map do
                        smartOrder[k] <- prop map k

                    smartOrderAt <- ofEpochMs(prop order "at")
                    smartDirty <- true

                // The table light's state, read by the helper (for the night blackout).
                let table: obj = (prop shared "table")

                tableLightOn <-
                    if isNull table then
                        None
                    else
                        match (prop table "on": obj) with
                        | :? bool as on -> Some on
                        | _ -> None

                let times: obj = (prop shared "times")

                if not(isNull times) then
                    for key in JS.Constructors.Object.keys times do
                        let t: obj = prop times key

                        match (prop t "value": obj), (prop t "since": obj) with
                        | :? string as value, (:? float as since) ->
                            if key = "supply" then
                                // The same state, and newer (or this one only guessed): taken.
                                match supplyOn with
                                | Some on when
                                    supplyCutFromHelper
                                    && on
                                    && value = "on"
                                    && abs(since - msOf supplySince) < 120000.0
                                    ->
                                    // The same return of power: the cut's length as the helper
                                    // worked it out.
                                    match (prop t "extra": obj) with
                                    | :? float as last when last > 0.0 ->
                                        supplyLastOutage <- last
                                        supplyCutFromHelper <- false
                                        supplyDirty <- true
                                    | _ -> ()
                                | Some on when
                                    (if on then "on" else "off") = value
                                    && (supplyGuessed || since > msOf supplySince)
                                    ->
                                    supplySince <- ofEpochMs since
                                    supplyGuessed <- false

                                    match (prop t "extra": obj) with
                                    | :? float as last -> supplyLastOutage <- last
                                    | _ -> ()

                                    supplyDirty <- true
                                | _ -> ()
                            elif key.StartsWith "freshener" then
                                freshAdopt state key value since
                            else
                                SceneStatus.adoptShared key value since
                        | _ -> ()

                let marks: obj = (prop shared "marks")

                if not(isNull marks) then
                    let later (key: string) (local: DateTime) =
                        match (prop marks key: obj) with
                        | :? float as ms when ms > msOf local -> Some(ofEpochMs ms)
                        | _ -> None

                    later "scene" smartSceneUntil
                    |> Option.iter(fun t -> smartSceneUntil <- t)

                    later "sensors" smartSensorsUntil
                    |> Option.iter(fun t -> smartSensorsUntil <- t)

                    later "tv" smartTvChangedAt
                    |> Option.iter(fun t -> smartTvChangedAt <- t)

            smartSyncing <- false
        }
        |> Async.StartImmediate
    | _ -> ()

/// Blackout: with no one home, the blackout switch on, or Sleep on and the table light off, every key and strip goes
/// black (Stream Deck's backlight cannot be turned off by a plugin, but black keys look off).
/// The end of either brings them back; a touch wakes them for 30 s. All from Homebridge.
let private darkWakeSeconds = 30.0
let mutable private darkOn = false
let mutable private darkWakeUntil = DateTime.MinValue
/// Keys / dials whose press woke the screen: their release is not acted on either.
let private darkSwallow = System.Collections.Generic.HashSet<string>()

let private darkCheck(state: PluginInnerState) =
    let cfg = sharedScene state

    let active(pick: Domain.SceneConfig -> string option) =
        cfg
        |> Option.bind pick
        |> Option.bind(SceneStatus.isActive state.characteristics)

    let sleep = active(fun c -> c.SleepId)
    let someoneHome = active(fun c -> c.SomeoneHomeId)
    let blackoutSwitch = active(fun c -> c.BlackoutId)

    // The table light from Homebridge; without one picked, the helper's reading.
    let table =
        match cfg |> Option.bind(fun c -> c.TableLightHbId) with
        | Some _ -> active(fun c -> c.TableLightHbId)
        | None -> tableLightOn

    let want =
        (someoneHome = Some false
         // The blackout switch only while Sleep is off (with Sleep on, the table light decides).
         || blackoutSwitch = Some true && sleep <> Some true
         || sleep = Some true && table = Some false)
        && DateTime.Now > darkWakeUntil

    if want <> darkOn then
        darkOn <- want
        state.replyAgent.Post <| PluginCommand.SetBlackout want

        state.replyAgent.Post
        <| PluginCommand.LogMessage(
            if want && someoneHome = Some false then
                "Blackout: no one home: keys and strips black"
            elif want && blackoutSwitch = Some true && sleep <> Some true then
                "Blackout: blackout switch on: keys and strips black"
            elif want then
                "Blackout: Sleep on, table light off: keys and strips black"
            else
                "Blackout: keys and strips shown again"
        )

/// A press, touch or turn while black wakes the screen for 30 s and does nothing else; one
/// while awake keeps it awake.
let private darkFilter (state: PluginInnerState) (msg: PluginEvent) =
    let wake(context: string option) =
        darkWakeUntil <- DateTime.Now.AddSeconds darkWakeSeconds

        if darkOn then
            darkOn <- false
            state.replyAgent.Post <| PluginCommand.SetBlackout false
            context |> Option.iter(fun c -> darkSwallow.Add c |> ignore)
            PluginEvent.Timer("", "smartnoop")
        else
            msg

    let awake = DateTime.Now < darkWakeUntil

    match msg with
    | PluginEvent.KeyDown(e, _)
    | PluginEvent.DialDown(e, _) when darkOn || awake -> wake(Some e.context)
    | PluginEvent.TouchTap(_, _)
    | PluginEvent.DialRotate(_, _) when darkOn || awake -> wake None
    | PluginEvent.KeyUp(e, _)
    | PluginEvent.DialUp(e, _) when darkSwallow.Remove e.context -> PluginEvent.Timer("", "smartnoop")
    | _ -> msg

let private smartApply (state: PluginInnerState) (post: PluginEvent -> unit) =
    smartShare state
    let assigned = smartAssign state

    // Logged when it changes: what each panel shows, and the setups known.
    let summary =
        let panels =
            assigned
            |> List.map(fun (p, kind) ->
                $"""{p.Slot}{(if p.IsEncoder then "d" else "k")}={(if kind = "" then "-" else kind)}""")
            |> String.concat " "

        $"""Smart Panels ({snd smartLayouts[smartLayout]}): {panels} | live: {String.concat "," smartLastLive} | setups: {String.concat "," (smartSources.Keys |> Seq.sort)} | scene: {(sharedScene state).IsSome} | app: {smartWantApp} -> {smartWantLayout} | pm2.5: {(purifierLayoutFor state (smartSetting "purifier")
                                                                                                                                                                                                                                                                         |> Option.bind(Purifier.pm25 state.characteristics)
                                                                                                                                                                                                                                                                         |> Option.map string
                                                                                                                                                                                                                                                                         |> Option.defaultValue "-")}"""

    if summary <> smartLogged then
        smartLogged <- summary
        state.replyAgent.Post <| PluginCommand.LogMessage summary

    // The sensor panel on a panel of its own (a dial or a key): the scene dial rests on the
    // scene status instead.
    let rest =
        if assigned |> List.exists(fun (_, k) -> k = "sensors") then
            "scene"
        else
            ""

    if rest <> smartSceneRest then
        smartSceneRest <- rest

        for p, kind in assigned do
            if
                kind = "scene"
                && p.Current = "scene"
                && p.IsEncoder
                && p.Action <> Domain.ActionName.SceneController
            then
                match smartSourceFor true "scene" with
                | Some(action, settings) when action <> Domain.ActionName.SceneController ->
                    smartSwap p action settings post
                | _ -> ()

    for p, kind in assigned do
        // The scene dial, left alone for 10 s (and not picking): the sensor status again.
        if
            kind = "scene"
            && p.Current = "scene"
            && p.IsEncoder
            && p.Action = Domain.ActionName.SceneController
            && (DateTime.Now - p.TouchedAt).TotalSeconds >= smartTouchSeconds
            && (scenePick p.Context).IsNone
        then
            match smartSourceFor true "scene" with
            | Some(action, settings) when action <> Domain.ActionName.SceneController ->
                smartSwap p action settings post
            | _ -> ()

        if kind = "switch" then
            if p.Current <> "switch" && p.Current <> "" && p.Action <> "" then
                post(PluginEvent.WillDisappear(smartEvent p p.Action "willDisappear", smartPayload p p.Settings))

            p.Current <- "switch"
            p.Action <- ""
            p.Settings <- null
            smartDrawSwitch state p
        elif kind <> p.Current then
            if p.Current <> "" && p.Action <> "" then
                post(PluginEvent.WillDisappear(smartEvent p p.Action "willDisappear", smartPayload p p.Settings))

            p.Current <- kind

            match (if kind = "" then None else smartSourceFor p.IsEncoder kind) with
            | Some(action, settings) ->
                p.Action <- action
                p.Settings <- settings
                p.Placeholder <- ""
                post(PluginEvent.WillAppear(smartEvent p action "willAppear", smartPayload p settings))
            | None ->
                p.Action <- ""
                p.Settings <- null
                smartDrawPlaceholder state p
        elif kind = "" then
            smartDrawPlaceholder state p


/// How long after a tap on an AC strip a second tap still counts as a double tap (ms).
/// A single tap acts only once this has passed.
let private acDoubleTapWindow = 350

let createPluginAgent() : MailboxProcessor<PluginEvent> =
    let mutable agent: MailboxProcessor<PluginEvent> option = None
    /// Numbers AC strip taps, so a late timer for an old tap is ignored.
    let tapCounter = ref 0

    scheduleTimer.Value <-
        fun context name ms -> afterDelay ms (fun () -> agent.Value.Post(PluginEvent.Timer(context, name)))

    // A background TV status read came back: one redraw, however many arrive meanwhile.
    postTvStatusRedraw.Value <-
        fun () ->
            if not tvStatusRedrawPending then
                tvStatusRedrawPending <- true
                agent.Value.Post(PluginEvent.Timer("", "tvstatus"))

    // A background washer read came back: one redraw, however many arrive meanwhile.
    postWasherRedraw.Value <-
        fun () ->
            if not washerRedrawPending then
                washerRedrawPending <- true
                agent.Value.Post(PluginEvent.Timer("", "washer"))

    // A spray was answered: the Freshener keys show it at once.
    postFreshRedraw.Value <- fun () -> agent.Value.Post(PluginEvent.Timer("", "freshener"))

    // What Claude Code is doing came back: the Claude keys show it at once.
    postClaudeRedraw.Value <- fun () -> agent.Value.Post(PluginEvent.Timer("", "claude"))

    // An Apple TV app icon for TV Status has loaded: draw it.
    TvStatus.onIconLoaded(fun () -> postTvStatusRedraw.Value())

    // A background Now Playing read came back: one redraw from it.
    postNpRedraw.Value <-
        fun () ->
            if not npRedrawPending then
                npRedrawPending <- true
                agent.Value.Post(PluginEvent.Timer("", "npdata"))

    // The background Homebridge poll came back: apply it and redraw.
    postHomebridgeData.Value <- fun () -> agent.Value.Post(PluginEvent.Timer("", "hbdata"))

    // A background energy read came back: one redraw, however many arrive meanwhile.
    postEnergyRedraw.Value <-
        fun () ->
            if not energyRedrawPending then
                energyRedrawPending <- true
                agent.Value.Post(PluginEvent.Timer("", "energy"))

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
            // Energy Total always draws as a list ("Add plugs" while it is empty).
            elif
                event.action = Domain.ActionName.EnergyTotal
                && setting.PowerDeviceList.IsNone
            then
                {
                    setting with
                        PowerDeviceList = Some [||]
                }
            // Sensors always draw as a list ("Pick sensors" while it is empty).
            elif event.action = Domain.ActionName.Sensors && setting.SensorList.IsNone then
                { setting with SensorList = Some [||] }
            else
                setting

        actions
        |> Map.add event.context {
            Setting = setting
            IsEncoder = payload.controller = "Encoder"
            LastRendered = ""
        }


    /// Smart Panels: their own events set them up; the rest go to the action they show. Every
    /// other action's setup is kept for them.
    let smartRoute (state: PluginInnerState) (msg: PluginEvent) : PluginEvent =
        let isSmart(e: Dto.Event) =
            e.action = Domain.ActionName.SmartPanel

        let skip = PluginEvent.Timer("", "smartnoop")

        // Panels appear one by one on a page change: one assignment once they are all there.
        let soon() =
            if not smartSoon then
                smartSoon <- true
                scheduleTimer.Value "" "smart" 150

            skip

        // The layout key: a press moves to the next layout.
        let switchPressed(e: Dto.Event) =
            match smartPanels.TryGetValue e.context with
            | true, _ when smartSwitches.Contains e.context ->
                smartLayout <- (smartLayout + 1) % smartLayouts.Length
                smartLayoutAt <- DateTime.Now
                agent.Value.Post(PluginEvent.Timer("", "smart"))
                true
            | _ -> false

        let isSwitch(e: Dto.Event) =
            smartSwitches.Contains e.context

        let sceneResting(e: Dto.Event) =
            match smartPanels.TryGetValue e.context with
            | true, p -> smartSceneResting p
            | _ -> false

        let sceneSwitcher(e: Dto.Event) =
            match smartPanels.TryGetValue e.context with
            | true, p ->
                p.IsEncoder
                && p.Current = "scene"
                && p.Action = Domain.ActionName.SceneController
                && (scenePick p.Context).IsNone
            | _ -> false

        let toController(e: Dto.Event) =
            match smartPanels.TryGetValue e.context with
            | true, p ->
                p.TouchedAt <- DateTime.Now
                smartSwap p Domain.ActionName.SceneController (emptyObj()) agent.Value.Post
            | _ -> ()

        let touched(e: Dto.Event) =
            match smartPanels.TryGetValue e.context with
            | true, p when p.Action <> "" ->
                p.TouchedAt <- DateTime.Now
                Some p
            | _ -> None

        let configure (p: SmartPanelInfo) (settings: obj) =
            let setting =
                Domain.tryParse<Domain.ActionSetting> settings
                |> Option.defaultValue Domain.emptyActionSetting

            p.Slot <- setting.Slot |> Option.defaultValue 1
            p.Idle <- setting.Control |> Option.defaultValue "auto"

        match msg with
        | PluginEvent.KeyUp(e, _)
        | PluginEvent.DialUp(e, _) when isSmart e && isSwitch e ->
            switchPressed e |> ignore
            skip
        | PluginEvent.TouchTap(e, _) when isSmart e && isSwitch e ->
            switchPressed e |> ignore
            skip
        | PluginEvent.KeyDown(e, _)
        | PluginEvent.DialDown(e, _) when isSmart e && isSwitch e -> skip
        | PluginEvent.DialRotate(e, _) when isSmart e && isSwitch e -> skip
        | PluginEvent.WillAppear(e, payload) when isSmart e ->
            let p =
                SmartPanelInfo(e.context, e.device, payload.controller = "Encoder", payload.coordinates)

            configure p payload.settings
            smartPanels[e.context] <- p
            smartPanelsChangedAt <- DateTime.Now
            soon()
        | PluginEvent.DidReceiveSettings(e, payload) when isSmart e ->
            match smartPanels.TryGetValue e.context with
            | true, p -> configure p payload.settings
            | _ -> ()

            soon()
        | PluginEvent.WillDisappear(e, payload) when isSmart e ->
            match smartPanels.TryGetValue e.context with
            | true, p ->
                smartPanels.Remove e.context |> ignore
                smartPanelsChangedAt <- DateTime.Now
                soon() |> ignore

                if p.Action <> "" then
                    PluginEvent.WillDisappear({ e with action = p.Action }, { payload with settings = p.Settings })
                else
                    skip
            | _ -> skip
        | PluginEvent.KeyDown(e, payload) when isSmart e ->
            match touched e with
            | Some p -> PluginEvent.KeyDown({ e with action = p.Action }, { payload with settings = p.Settings })
            | None -> skip
        | PluginEvent.KeyUp(e, payload) when isSmart e ->
            match touched e with
            | Some p -> PluginEvent.KeyUp({ e with action = p.Action }, { payload with settings = p.Settings })
            | None -> skip
        // The scene dial: the sensor status takes taps and presses as Sensors does (cycling its
        // panels); a turn brings up the scene switcher and starts picking. On the switcher, a
        // tap goes back to the sensor status.
        | PluginEvent.TouchTap(e, _) when isSmart e && sceneSwitcher e ->
            match smartPanels.TryGetValue e.context, smartSourceFor true "scene" with
            | (true, p), Some(action, settings) when action <> Domain.ActionName.SceneController ->
                smartSwap p action settings agent.Value.Post
            | _ -> ()

            skip
        // Alone, while something plays: a turn on anything but Now Playing (the purifier's air
        // page, a flash, the inverter) goes back to Now Playing and holds it for a while. The
        // scene dial still turns to the scene switcher.
        | PluginEvent.DialRotate(e, _) when
            isSmart e
            && List.contains "nowplaying" smartNewsLive
            && (match smartPanels.TryGetValue e.context with
                | true, p ->
                    p.Current = smartLoneShown
                    && p.Current <> "nowplaying"
                    && p.Current <> "scene"
                | _ -> false)
            ->
            smartAirSwapHold <- DateTime.Now.AddSeconds smartAirSwapHoldSeconds
            smartFlashUntil <- DateTime.Now
            soon()
        | PluginEvent.DialRotate(e, payload) when isSmart e && (sceneResting e || sceneSwitcher e) ->
            // At rest or on the switcher after a pick: any turn picks (no press needed).
            if sceneResting e then
                toController e
            else
                touched e |> ignore

            agent.Value.Post(
                PluginEvent.DialRotate(
                    {
                        e with
                            action = Domain.ActionName.SceneController
                    },
                    {
                        payload with
                            settings = emptyObj()
                            pressed = true
                    }
                )
            )

            skip
        | PluginEvent.DialDown(e, payload) when isSmart e ->
            match touched e with
            | Some p -> PluginEvent.DialDown({ e with action = p.Action }, { payload with settings = p.Settings })
            | None -> skip
        | PluginEvent.DialUp(e, payload) when isSmart e ->
            match touched e with
            | Some p -> PluginEvent.DialUp({ e with action = p.Action }, { payload with settings = p.Settings })
            | None -> skip
        | PluginEvent.DialRotate(e, payload) when isSmart e ->
            match touched e with
            | Some p -> PluginEvent.DialRotate({ e with action = p.Action }, { payload with settings = p.Settings })
            | None -> skip
        | PluginEvent.TouchTap(e, payload) when isSmart e ->
            match touched e with
            | Some p -> PluginEvent.TouchTap({ e with action = p.Action }, { payload with settings = p.Settings })
            | None -> skip
        | PluginEvent.WillAppear(e, payload) when not(smartPanels.ContainsKey e.context) ->
            smartNote e.action e.context payload.controller payload.settings false
            msg
        | PluginEvent.DidReceiveSettings(e, payload) when not(smartPanels.ContainsKey e.context) ->
            smartNote e.action e.context payload.controller payload.settings true
            msg
        | _ -> msg

    agent <-
        MailboxProcessor.Start(fun inbox ->
            let rec idle() =
                async {
                    let! msg = inbox.Receive()

                    match msg with
                    | PluginEvent.Connected(startArgs, replyAgent) ->
                        smartPluginUuid <- startArgs.UUID
                        replyAgent.Post <| PluginCommand.GetGlobalSettings

                        replyAgent.Post
                        <| PluginCommand.LogMessage $"Plugin started: {startArgs.ApplicationInfo.plugin.version}"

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
                            acActions = Map.empty
                            acLayouts = Map.empty
                            acAdjusting = Map.empty
                            acPressTurned = Set.empty
                            acConfirmOff = Set.empty
                            acPendingOn = Map.empty
                            acTapPending = Map.empty
                            purifierActions = Map.empty
                            purifierLayouts = Map.empty
                            purifierPages = Map.empty
                            purifierPressTurned = Set.empty
                            purifierTapPending = Map.empty
                            purifierKeyInfo = Map.empty
                            purifierTargets = Map.empty
                            energyActions = Map.empty
                            tvStatusActions = Map.empty
                            sceneActions = Map.empty
                            washerActions = Map.empty
                            serviceBridges = Map.empty
                            optimisticUntil = Map.empty
                            lastTick = DateTime.Now
                            updateInterval = 0
                            globals = None
                            stopTimer = None
                        }

                        return! loop state
                    | _ ->
                        console.warn($"Idle plugin agent received unexpected message %A{msg}", msg)
                        return! idle()
                }

            and loop state =
                async {
                    // Not logged: events arrive many times a second (dials, timers, background
                    // reads), and the console keeps every logged object, so the plugin's memory grew.
                    let! msg = inbox.Receive()
                    let msg = darkFilter state (smartRoute state msg)

                    match msg with
                    | PluginEvent.DidReceiveGlobalSettings settings ->
                        smartLoad state settings

                        let state =
                            match Domain.tryParse<Domain.GlobalSettings> settings with
                            | Some(Value = settings) ->
                                // A helper change alone keeps the Homebridge client (and its login).
                                let sameLogin =
                                    state.globals
                                    |> Option.exists(fun g ->
                                        g.Host = settings.Host
                                        && g.UserName = settings.UserName
                                        && g.Password = settings.Password)

                                {
                                    state with
                                        client =
                                            if sameLogin && state.client.IsSome then
                                                state.client
                                            else
                                                Some(Client.HomebridgeClient settings)
                                        updateInterval = settings.UpdateInterval
                                        globals = Some settings
                                }
                                |> updateTimer
                            | _ -> state

                        return! loop state
                    | PluginEvent.KeyUp(event, payload) when event.action = Domain.ActionName.Ac ->
                        let state = pressAcKey state event.context payload.settings |> renderAcActions
                        return! loop state
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.Ac ->
                        // Power only changes with press-and-turn, never with a plain touch or press:
                        // - off: press and turn right turns it on (main switch first, if it is off)
                        // - on, fan at its lowest: press and turn left asks "Turn off the AC?";
                        //   a tap on the strip turns it off, turning right dismisses the question
                        let context = event.context
                        let setting = acSettingFor state context

                        let state =
                            match acFor state context with
                            | None -> state
                            | Some _ when state.acConfirmOff.Contains context ->
                                if payload.ticks > 0 then
                                    {
                                        state with
                                            acConfirmOff = state.acConfirmOff.Remove context
                                    }
                                else
                                    state
                            | Some layout when payload.pressed ->
                                if mainOff state setting || not(acIsOn state layout) then
                                    if payload.ticks > 0 then
                                        startAc state context setting layout
                                    else
                                        state
                                elif payload.ticks < 0 && fanAtLowest state layout then
                                    {
                                        state with
                                            acConfirmOff = state.acConfirmOff.Add context
                                    }
                                else
                                    turnAcFan state context layout payload.ticks
                            // Main switch off: the controls are greyed out, plain turning does nothing.
                            | Some _ when mainOff state setting -> state
                            | Some layout -> changeAcTemperature state context layout payload.ticks

                        return! loop(renderAcActions state)
                    // A plain press does nothing: accidental presses must not switch the AC.
                    | PluginEvent.DialUp(event, _)
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.Ac -> return! loop state
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.Ac ->
                        // While "Turn off the AC?" shows, a tap confirms it straight away.
                        // Otherwise (AC on, main switch on): one tap toggles swing, two taps in
                        // quick succession step the mode. Taps never change power.
                        let context = event.context
                        let setting = acSettingFor state context

                        let state =
                            match acFor state context with
                            | Some layout when state.acConfirmOff.Contains context ->
                                let state =
                                    if acIsOn state layout then
                                        writeAc state context layout.UniqueId "Active" 0.0
                                    else
                                        state

                                {
                                    state with
                                        acConfirmOff = state.acConfirmOff.Remove context
                                }
                            | Some layout when acIsOn state layout && not(mainOff state setting) ->
                                if state.acTapPending.ContainsKey context then
                                    // Second tap in time: a double tap.
                                    {
                                        cycleAcMode state context layout with
                                            acTapPending = state.acTapPending.Remove context
                                    }
                                else
                                    // First tap: wait to see whether a second one follows.
                                    tapCounter.Value <- tapCounter.Value + 1
                                    let tap = tapCounter.Value

                                    afterDelay acDoubleTapWindow (fun () ->
                                        agent.Value.Post(PluginEvent.Timer(context, $"actap:{tap}")))

                                    {
                                        state with
                                            acTapPending = state.acTapPending.Add(context, tap)
                                    }
                            | _ -> state

                        return! loop(renderAcActions state)
                    | PluginEvent.Timer(context, name) when name.StartsWith "actap:" ->
                        // No second tap came: it was a single tap, so toggle swing.
                        let tap = int(name.Substring 6)

                        let state =
                            match state.acTapPending.TryFind context, acFor state context with
                            | Some pending, Some layout when pending = tap ->
                                let state = {
                                    state with
                                        acTapPending = state.acTapPending.Remove context
                                }

                                if acIsOn state layout && not(mainOff state (acSettingFor state context)) then
                                    toggleAc state context layout.UniqueId "SwingMode"
                                else
                                    state
                            | _ -> state

                        return! loop(renderAcActions state)
                    | PluginEvent.KeyUp(event, _) when event.action = Domain.ActionName.SceneController ->
                        let context = event.context

                        let state =
                            match state.sceneActions |> Map.tryFind context with
                            | Some action when sceneControlOf action = "dynamic" ->
                                // Each press shows the next scene; it is set once the presses stop.
                                moveScenePick state context 1 (scenePickKeyMs + 1500)
                                scenePickVersion <- scenePickVersion + 1
                                scheduleTimer.Value context $"scpick:{scenePickVersion}" scenePickKeyMs
                                state
                            | _ -> sceneControlPress state context

                        return! loop(renderSceneStatus state)
                    | PluginEvent.Timer(context, name) when name.StartsWith "scpick:" ->
                        let state =
                            if int(name.Substring 7) = scenePickVersion then
                                setScenePick state context
                            else
                                state

                        return! loop(renderSceneStatus state)
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.SceneController ->
                        match state.sceneActions |> Map.tryFind event.context with
                        | Some action when
                            sceneControlOf action = "dynamic"
                            && (payload.pressed || (scenePick event.context).IsSome)
                            ->
                            // Press and turn starts picking; once the picker shows, plain turns
                            // move it too. The countdown starts again on every move.
                            let context = event.context
                            let seconds = scenePickDialSeconds
                            moveScenePick state context payload.ticks (seconds * 1000 + 1500)
                            sceneConfirmed.Remove context |> ignore
                            scenePickDeadline[context] <- DateTime.Now.AddSeconds(float seconds)
                            scenePickVersion <- scenePickVersion + 1

                            for second in 1..seconds do
                                scheduleTimer.Value context $"scdial:{scenePickVersion}:{second}" (second * 1000)

                            return! loop(renderSceneStatus state)
                        | _ -> return! loop state
                    | PluginEvent.Timer(context, name) when name.StartsWith "scdial:" ->
                        // Countdown: redraw each second; at the end, set the pick.
                        let parts = name.Split ':'

                        let state =
                            if int parts[1] <> scenePickVersion then
                                state
                            elif int parts[2] >= scenePickDialSeconds then
                                setScenePick state context
                            else
                                state

                        return! loop(renderSceneStatus state)
                    | PluginEvent.Timer(_, "scconfirm") -> return! loop(renderSceneStatus state)
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.SceneController ->
                        moviePressedAt[event.context] <- DateTime.Now
                        return! loop state
                    | PluginEvent.KeyDown(event, _) when event.action = Domain.ActionName.SceneController ->
                        moviePressedAt[event.context] <- DateTime.Now
                        return! loop state
                    | PluginEvent.Timer(_, "scmovie") -> return! loop(renderSceneStatus state)
                    | PluginEvent.DialUp(event, _) when event.action = Domain.ActionName.SceneController ->
                        let context = event.context

                        let state =
                            match state.sceneActions |> Map.tryFind context with
                            | Some action when sceneControlOf action = "dynamic" ->
                                // Picking (press and turn): the countdown sets it. A plain press,
                                // after a failure, resets (lock and scene-set off).
                                if (scenePick context).IsSome then state
                                elif sceneFailed state context then resetScene state context
                                else state
                            | _ -> sceneControlPress state context

                        return! loop(renderSceneStatus state)
                    | PluginEvent.TouchTap(event, payload) when event.action = Domain.ActionName.SceneController ->
                        let context = event.context

                        let state =
                            match state.sceneActions |> Map.tryFind context, sharedScene state with
                            | Some action, Some _ when sceneControlOf action = "dynamic" ->
                                // Dynamic: the bedroom lights only through the picker (turn); a
                                // tap retries after a failure.
                                retryScene state context
                            | _ ->
                                // A long touch counts as a long press (Movie Mode).
                                if payload.hold then
                                    moviePressedAt[context] <- DateTime.MinValue
                                else
                                    moviePressedAt.Remove context |> ignore

                                sceneControlPress state context

                        return! loop(renderSceneStatus state)
                    | PluginEvent.KeyUp(event, _) when event.action = Domain.ActionName.SceneStatus ->
                        return! loop(retryScene state event.context |> renderSceneStatus)
                    | PluginEvent.DialUp(event, _) when event.action = Domain.ActionName.SceneStatus ->
                        return! loop(retryScene state event.context |> renderSceneStatus)
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.SceneStatus ->
                        return! loop(retryScene state event.context |> renderSceneStatus)
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.SceneStatus ->
                        return! loop state
                    | PluginEvent.DialRotate(event, _) when event.action = Domain.ActionName.SceneStatus ->
                        return! loop state
                    | PluginEvent.Timer(context, name) when name.StartsWith "scretry:" ->
                        let! state = sceneRetryStep state context (int(name.Substring 8))
                        let state = renderSceneStatus state
                        let! state = renderEnergy state
                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when Domain.ActionName.isScene event.action ->
                        if event.action = Domain.ActionName.SceneController then
                            sceneControllers.Add event.context |> ignore

                        scenePicks.Remove event.context |> ignore

                        let! state =
                            {
                                state with
                                    sceneActions = state.sceneActions |> track event payload
                            }
                            |> updateActions

                        return! loop state
                    | PluginEvent.KeyUp(event, payload) when event.action = Domain.ActionName.Purifier ->
                        let state =
                            pressPurifierKey state event.context payload.settings
                            |> renderPurifierActions

                        return! loop state
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.Purifier ->
                        // Turn: fan speed (while on). Press and turn: pick Night mode or continuous
                        // monitoring; the release toggles it.
                        let context = event.context

                        let state =
                            match purifierFor state context with
                            | None -> state
                            | Some layout when payload.pressed ->
                                let toggles = purifierToggles layout

                                if not toggles.IsEmpty then
                                    let cursor =
                                        match purifierToggleCursor.TryGetValue context with
                                        | true, c ->
                                            ((c + payload.ticks) % toggles.Length + toggles.Length) % toggles.Length
                                        | _ -> 0

                                    purifierToggleCursor[context] <- cursor
                                    pressedTurnCounter <- pressedTurnCounter + 1
                                    let turn = pressedTurnCounter
                                    lastPressedTurn[context] <- turn

                                    if not(releaseSeen.Contains context) then
                                        scheduleTimer.Value context $"purel:{turn}" releaseFallbackMs

                                {
                                    state with
                                        purifierPressTurned = state.purifierPressTurned.Add context
                                }
                            | Some layout when Purifier.isOn state.characteristics layout ->
                                turnPurifierFan state context layout payload.ticks
                            | Some _ -> state

                        return! loop(renderPurifierActions state)
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.Purifier ->
                        return! loop state
                    | PluginEvent.DialUp(event, _) when event.action = Domain.ActionName.Purifier ->
                        // A press without a turn: power. After press and turn: the picked toggle.
                        let context = event.context
                        releaseSeen.Add context |> ignore

                        let state =
                            if state.purifierPressTurned.Contains context then
                                let state = pickPurifierToggle state context

                                {
                                    state with
                                        purifierPressTurned = state.purifierPressTurned.Remove context
                                }
                            else
                                match purifierFor state context with
                                | Some layout -> togglePurifierPower state context layout
                                | None -> state

                        return! loop(renderPurifierActions state)
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.Purifier ->
                        // A tap: next info page. (Continuous monitoring is on press and turn.)
                        let context = event.context

                        let state =
                            match purifierFor state context with
                            | Some _ when state.purifierTapPending.ContainsKey context -> state
                            | Some _ ->
                                tapCounter.Value <- tapCounter.Value + 1
                                let tap = tapCounter.Value

                                afterDelay acDoubleTapWindow (fun () ->
                                    agent.Value.Post(PluginEvent.Timer(context, $"putap:{tap}")))

                                {
                                    state with
                                        purifierTapPending = state.purifierTapPending.Add(context, tap)
                                }
                            | None -> state

                        return! loop(renderPurifierActions state)
                    | PluginEvent.Timer(_, "tvsvol") -> return! loop(renderTvStatus state)
                    | PluginEvent.Timer(_, "npvol")
                    | PluginEvent.Timer(_, "nppick") ->
                        let! state = renderNowPlayingWith true state
                        return! loop state
                    | PluginEvent.Timer(_, "tvstatus") ->
                        tvStatusRedrawPending <- false
                        return! loop(renderTvStatus state)
                    | PluginEvent.Timer(_, "washer") ->
                        washerRedrawPending <- false
                        return! loop(renderWasher state)
                    | PluginEvent.Timer(_, "washerread") -> return! loop(renderWasherWith true state)
                    | PluginEvent.Timer(_, "freshener") ->
                        renderFreshener state
                        return! loop state
                    | PluginEvent.Timer(_, "claude") ->
                        renderClaude state
                        return! loop state
                    | PluginEvent.KeyUp(event, _)
                    | PluginEvent.DialDown(event, _)
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.Claude ->
                        pressClaude state event.context
                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.Claude ->
                        trackClaude event.context (payload.controller = "Encoder") payload.settings
                        renderClaude state
                        return! loop state
                    | PluginEvent.KeyDown(event, _)
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.Freshener ->
                        freshDownAt[event.context] <- DateTime.Now
                        return! loop state
                    | PluginEvent.KeyUp(event, _)
                    | PluginEvent.DialUp(event, _) when event.action = Domain.ActionName.Freshener ->
                        releaseFreshener state event.context
                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.Freshener ->
                        trackFreshener event.context (payload.controller = "Encoder") payload.settings
                        renderFreshener state
                        return! loop state
                    | PluginEvent.KeyDown(event, _) when event.action = Domain.ActionName.Washer ->
                        washerDownAt[event.context] <- DateTime.Now
                        return! loop state
                    | PluginEvent.KeyUp(event, _) when event.action = Domain.ActionName.Washer ->
                        return! loop(releaseWasherKey state event.context)
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.Washer ->
                        return! loop(pressWasher state event.context)
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.Washer ->
                        return! loop(nextWasherPage state event.context)
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.Washer ->
                        let state = {
                            state with
                                washerActions = state.washerActions |> track event payload
                        }

                        return! loop(renderWasherWith true state)
                    | PluginEvent.KeyUp(event, _) when event.action = Domain.ActionName.TvStatus ->
                        // A key shows the status only: a press asks the helper again now.
                        return! loop(renderTvStatusWith true state)
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.TvStatus ->
                        // Tap: the other pane (status / inputs).
                        // Tap: the next page (status, inputs, brightness, input info).
                        let count =
                            match state.tvStatusActions |> Map.tryFind event.context with
                            | Some action ->
                                let pages =
                                    TvStatus.pages
                                        action.Setting.AccessoryId.IsSome
                                        action.Setting.StatusVolumeId.IsSome

                                pages.Length
                            | None -> 2

                        let page =
                            match tvsPages.TryGetValue event.context with
                            | true, page -> page
                            | _ -> 0

                        tvsPages[event.context] <- (page + 1) % count
                        tvsCursors.Remove event.context |> ignore
                        tvsTouched event.context
                        return! loop(renderTvStatusWith true state)
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.TvStatus ->
                        // A new press starts from the current input.
                        tvsCursors.Remove event.context |> ignore
                        tvsTouched event.context
                        return! loop(renderTvStatus state)
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.TvStatus ->
                        // Press and turn picks an input; a plain turn does nothing.
                        tvsTouched event.context

                        if payload.pressed then
                            pressedTurnCounter <- pressedTurnCounter + 1
                            let turn = pressedTurnCounter
                            lastPressedTurn[event.context] <- turn

                            if not(releaseSeen.Contains event.context) then
                                scheduleTimer.Value event.context $"tvsrel:{turn}" releaseFallbackMs

                            return! loop(moveTvsCursor state event.context payload.ticks)
                        else
                            // A plain turn on the Brightness page sets the brightness.
                            match state.tvStatusActions |> Map.tryFind event.context with
                            | Some action when tvsPageName action event.context = "brightness" ->
                                return! loop(turnTvBrightness state event.context payload.ticks)
                            | Some action when tvsPageName action event.context = "volume" ->
                                return! loop(turnTvSound state event.context payload.ticks)
                            // The home (Status) page: a plain turn is the volume.
                            | Some action when
                                tvsPageName action event.context = "status"
                                && action.Setting.StatusVolumeId.IsSome
                                ->
                                tvsVolumeFlash[event.context] <- DateTime.Now + TimeSpan.FromSeconds 2.0
                                scheduleTimer.Value event.context "tvsvol" 2100
                                return! loop(turnTvSound state event.context payload.ticks)
                            | _ -> return! loop state
                    | PluginEvent.DialUp(event, _) when event.action = Domain.ActionName.TvStatus ->
                        releaseSeen.Add event.context |> ignore
                        tvsTouched event.context

                        // Released after turning: switch. A plain press: read the TV again now.
                        if tvsCursors.ContainsKey event.context then
                            return! loop(switchTvsInput state event.context)
                        else
                            return! loop(renderTvStatusWith true state)
                    | PluginEvent.Timer(context, name) when name.StartsWith "tvsrel:" ->
                        // No dialUp came (Dial Stack): the turning stopped, so switch now.
                        if
                            not(releaseSeen.Contains context)
                            && lastPressedTurn.TryGetValue context = (true, int(name.Substring 7))
                        then
                            return! loop(switchTvsInput state context)
                        else
                            return! loop state
                    | PluginEvent.Timer(context, name) when name.StartsWith "tvirel:" ->
                        // TV Input: the same fallback when no dialUp comes.
                        if
                            not(releaseSeen.Contains context)
                            && lastPressedTurn.TryGetValue context = (true, int(name.Substring 7))
                        then
                            return! loop(releaseTvDial state context |> renderTvActions)
                        else
                            return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.TvStatus ->
                        let state = {
                            state with
                                tvStatusActions = state.tvStatusActions |> track event payload
                        }

                        return! loop(renderTvStatus state)
                    | PluginEvent.Timer(_, "energy") ->
                        energyRedrawPending <- false
                        let! state = renderEnergy state
                        return! loop state
                    | PluginEvent.Timer(context, name) when name.StartsWith "pusync:" ->
                        let! state = syncPurifier state context (int(name.Substring 7))
                        return! loop(renderPurifierActions state)
                    | PluginEvent.Timer(context, name) when name.StartsWith "purel:" ->
                        // No dialUp came (Dial Stack): the turning stopped, so toggle now.
                        if
                            not(releaseSeen.Contains context)
                            && lastPressedTurn.TryGetValue context = (true, int(name.Substring 6))
                        then
                            let state = {
                                pickPurifierToggle state context with
                                    purifierPressTurned = state.purifierPressTurned.Remove context
                            }

                            return! loop(renderPurifierActions state)
                        else
                            return! loop state
                    | PluginEvent.Timer(context, name) when name.StartsWith "putap:" ->
                        let tap = int(name.Substring 6)

                        let state =
                            match state.purifierTapPending.TryFind context with
                            | Some pending when pending = tap ->
                                let page = (purifierPage state context + 1) % Purifier.pageCount

                                // Moved off the air page high PM brought up: leave it be until PM is down.
                                match purifierAirAuto.TryGetValue context with
                                | true, "shown" -> purifierAirAuto[context] <- "cancelled"
                                | _ -> ()

                                {
                                    state with
                                        purifierTapPending = state.purifierTapPending.Remove context
                                        purifierPages = state.purifierPages |> Map.add context page
                                }
                            | _ -> state

                        return! loop(renderPurifierActions state)
                    | PluginEvent.DidReceiveSettings(event, payload) when
                        event.action = Domain.ActionName.Purifier
                        || Domain.ActionName.isEnergy event.action
                        ->
                        let tracked =
                            if event.action = Domain.ActionName.Purifier then
                                {
                                    state with
                                        purifierActions = state.purifierActions |> track event payload
                                }
                            else
                                {
                                    state with
                                        energyActions = state.energyActions |> track event payload
                                }

                        let! state = updateActions tracked

                        return! loop state
                    | PluginEvent.DidReceiveSettings(event, payload) when event.action = Domain.ActionName.Ac ->
                        let! state =
                            {
                                state with
                                    acActions = state.acActions |> track event payload
                            }
                            |> updateActions

                        return! loop state
                    | PluginEvent.KeyUp(event, payload) when event.action = Domain.ActionName.TvInput ->
                        let state = pressTvKey state event.context payload.settings |> renderTvActions

                        return! loop state
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.TvInput ->
                        // Press and turn picks an input; a plain turn does nothing.
                        if payload.pressed then
                            pressedTurnCounter <- pressedTurnCounter + 1
                            let turn = pressedTurnCounter
                            lastPressedTurn[event.context] <- turn

                            if not(releaseSeen.Contains event.context) then
                                scheduleTimer.Value event.context $"tvirel:{turn}" releaseFallbackMs

                            let state = moveTvCursor state event.context payload.ticks |> renderTvActions
                            return! loop state
                        else
                            return! loop state
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.TvInput ->
                        // A new press starts from the current input, not an old highlight.
                        let state =
                            {
                                state with
                                    tvCursors = state.tvCursors |> Map.remove event.context
                            }
                            |> renderTvActions

                        return! loop state
                    | PluginEvent.DialUp(event, _) when event.action = Domain.ActionName.TvInput ->
                        releaseSeen.Add event.context |> ignore
                        let state = releaseTvDial state event.context |> renderTvActions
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
                    | PluginEvent.KeyUp(event, _) when
                        event.action = Domain.ActionName.Sensors
                        && sensorPanel event.context = "scene"
                        && sceneFailed state event.context
                        ->
                        // Sensors scene panel after a failure: a key press retries the scene.
                        let state = retryScene state event.context
                        let! state = renderEnergy state
                        return! loop state
                    | PluginEvent.DialUp(event, _) when
                        event.action = Domain.ActionName.Sensors
                        && sensorPanel event.context = "scene"
                        ->
                        // Sensors scene panel: a dial press retries after a failure (else the alert).
                        let state = retryScene state event.context
                        let! state = renderEnergy state
                        return! loop state
                    | PluginEvent.KeyUp(event, _)
                    | PluginEvent.TouchTap(event, _) when event.action = Domain.ActionName.Sensors ->
                        // Sensors: a press or tap steps through the panels: climate / doors, motion,
                        // then the scene (when a Scene Status setup exists).
                        let context = event.context

                        // Set to one panel (Show): a tap only reads the sensors again.
                        let fixedPanel = sensorFixed.ContainsKey context

                        // Showing a panel because of news: a tap goes back to the picked one.
                        let auto =
                            match sensorAutoPanel.TryGetValue context with
                            | true, (_, until) -> until > DateTime.Now
                            | _ -> false

                        sensorAutoPanel.Remove context |> ignore

                        // Climate / doors, (the climate while a door is open), motion, scene,
                        // then the power supply.
                        let hasSupply = sharedScene state |> Option.exists(fun cfg -> cfg.SupplyId.IsSome)

                        if auto || fixedPanel then
                            ()
                        elif sensorSupplyPanel.Remove context then
                            ()
                        elif sensorScenePanel.Remove context then
                            if hasSupply then
                                sensorSupplyPanel.Add context |> ignore
                        elif sensorMotionPanel.Remove context then
                            if (sharedScene state).IsSome then
                                sensorScenePanel.Add context |> ignore
                            elif hasSupply then
                                sensorSupplyPanel.Add context |> ignore
                        elif sensorClimatePanel.Remove context then
                            sensorMotionPanel.Add context |> ignore
                        // A door open: the doors, then the climate page, then motion.
                        elif sensorDoorOpen.Contains context then
                            sensorClimatePanel.Add context |> ignore
                        else
                            sensorMotionPanel.Add context |> ignore

                        let! state = refreshEnergy state context
                        return! loop state
                    | PluginEvent.KeyUp(event, _)
                    | PluginEvent.DialUp(event, _)
                    | PluginEvent.TouchTap(event, _) when Domain.ActionName.isEnergy event.action ->
                        // Readings only: a press or tap reads this plug again now, fresh.
                        let! state = refreshEnergy state event.context
                        return! loop state
                    | PluginEvent.DialRotate(event, _)
                    | PluginEvent.DialDown(event, _) when Domain.ActionName.isEnergy event.action -> return! loop state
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
                    | PluginEvent.TouchTap(event, payload) when event.action = Domain.ActionName.NowPlaying ->
                        let pickOpen =
                            match npPick.TryGetValue event.context with
                            | true, (_, until) -> until > DateTime.Now
                            | _ -> false

                        match state.nowPlaying |> Map.tryFind event.context with
                        | Some action ->
                            let url = Domain.helperBase state.globals action.Setting

                            let info =
                                match npInfos.TryGetValue url with
                                | true, info -> info
                                | _ -> null

                            if payload.hold then
                                // A long touch opens the Shuffle / Repeat picker, or closes it.
                                if pickOpen then
                                    npPick.Remove event.context |> ignore
                                else
                                    // Opens on Shuffle (Repeat when only it is offered; AutoPlay alone otherwise).
                                    let first =
                                        if npCanShuffle info then 1
                                        elif npCanRepeat info then 2
                                        else 0

                                    npPick[event.context] <- (first, DateTime.Now.AddSeconds npPickSeconds)
                                    scheduleTimer.Value event.context "nppick" (int(npPickSeconds * 1000.0) + 100)
                            elif pickOpen then
                                // A tap changes the picked one.
                                let index, _ = npPick[event.context]
                                npPickToggle event.context url info index
                                npPick[event.context] <- (index, DateTime.Now.AddSeconds npPickSeconds)
                                scheduleTimer.Value event.context "nppick" (int(npPickSeconds * 1000.0) + 100)
                            else
                                NowPlaying.sendCommand(url, "play_pause")
                        | None -> ()

                        let! state =
                            if payload.hold || pickOpen then
                                renderNowPlayingWith true state
                            else
                                async { return state }

                        return! loop state
                    | PluginEvent.DialDown(event, _) when
                        event.action = Domain.ActionName.NowPlaying
                        && (match npPick.TryGetValue event.context with
                            | true, (_, until) -> until > DateTime.Now
                            | _ -> false)
                        ->
                        // The picker open: a press changes the picked one, as a tap does.
                        match state.nowPlaying |> Map.tryFind event.context with
                        | Some action ->
                            let url = Domain.helperBase state.globals action.Setting

                            let info =
                                match npInfos.TryGetValue url with
                                | true, info -> info
                                | _ -> null

                            let index, _ = npPick[event.context]
                            npPickToggle event.context url info index
                            npPick[event.context] <- (index, DateTime.Now.AddSeconds npPickSeconds)
                            scheduleTimer.Value event.context "nppick" (int(npPickSeconds * 1000.0) + 100)
                        | None -> ()

                        let! state = renderNowPlayingWith true state
                        return! loop state
                    | PluginEvent.DialDown(event, _) when event.action = Domain.ActionName.NowPlaying ->
                        match state.nowPlaying |> Map.tryFind event.context with
                        | Some action when action.Setting.PressTurnSkip = Some true ->
                            // Press-and-turn skips tracks: play/pause waits for the release, and
                            // only happens if the dial was not turned meanwhile.
                            npPressed.Add event.context |> ignore
                            npPressTurned.Remove event.context |> ignore
                        | Some action ->
                            NowPlaying.sendCommand(Domain.helperBase state.globals action.Setting, "play_pause")
                        | None -> ()

                        return! loop state
                    | PluginEvent.DialUp(event, _) when event.action = Domain.ActionName.NowPlaying ->
                        match state.nowPlaying |> Map.tryFind event.context with
                        | Some action when npPressed.Remove event.context ->
                            if not(npPressTurned.Remove event.context) then
                                NowPlaying.sendCommand(Domain.helperBase state.globals action.Setting, "play_pause")
                        | _ -> ()

                        return! loop state
                    | PluginEvent.DialRotate(event, payload) when event.action = Domain.ActionName.NowPlaying ->
                        let url = helperUrl state payload.settings

                        let setting =
                            Domain.tryParse<Domain.ActionSetting> payload.settings
                            |> Option.defaultValue Domain.emptyActionSetting

                        let pickOpen =
                            match npPick.TryGetValue event.context with
                            | true, (_, until) -> until > DateTime.Now
                            | _ -> false

                        if pickOpen && not payload.pressed then
                            // The picker open: a turn picks Shuffle or Repeat.
                            let index, _ = npPick[event.context]

                            let index =
                                if payload.ticks > 0 then min (npPickRows - 1) (index + 1)
                                elif payload.ticks < 0 then max 0 (index - 1)
                                else index

                            npPick[event.context] <- (index, DateTime.Now.AddSeconds npPickSeconds)
                            scheduleTimer.Value event.context "nppick" (int(npPickSeconds * 1000.0) + 100)
                            let! state = renderNowPlayingWith true state
                            return! loop state
                        elif payload.pressed && setting.PressTurnSkip = Some true then
                            // Press and turn: one skip per 400 ms, however fast the dial spins.
                            npPressTurned.Add event.context |> ignore
                            let now = DateTime.Now

                            let last =
                                match npLastSkip.TryGetValue event.context with
                                | true, at -> at
                                | _ -> DateTime.MinValue

                            if (now - last).TotalMilliseconds >= 400.0 then
                                npLastSkip[event.context] <- now

                                NowPlaying.sendCommand(
                                    url,
                                    npTrackCommand url (if payload.ticks > 0 then "next" else "previous")
                                )

                            return! loop state
                        else
                            npVolumeFlash[event.context] <- DateTime.Now + TimeSpan.FromSeconds 2.0
                            scheduleTimer.Value event.context "npvol" 2100
                            // Volume: the configured presses per detent, capped so a fast spin
                            // does not blast the volume.
                            let step = setting.VolumeStep |> Option.defaultValue 1 |> max 1 |> min 5

                            let tv = npTv state.updateInterval url setting
                            let tvSpeakers = tv |> Option.exists TvStatus.onTvSpeakers

                            match
                                setting.AccessoryId
                                |> Option.filter(fun _ -> not tvSpeakers)
                                |> Option.bind(fun id ->
                                    state.characteristics
                                    |> Map.tryFind(id, "RotationSpeed")
                                    |> Option.map(fun ch -> id, ch))
                            with
                            | _ when tvSpeakers && (tv |> Option.exists(fun tv -> tv.Volume.IsSome)) ->
                                // Sound on the TV speakers (eARC off): set the TV's own volume.
                                let tv = tv.Value

                                let current =
                                    match npVolumeShown.TryGetValue event.context with
                                    | true, (volume, until) when until > DateTime.Now -> volume
                                    | _ -> tv.Volume.Value

                                let target = current + float(payload.ticks * step) |> min 100.0 |> max 0.0
                                npVolumeShown[event.context] <- (target, DateTime.Now.AddSeconds 4.0)

                                async {
                                    let! error = TvStatus.setVolume(url, tv.Id, int target) |> Async.AwaitPromise

                                    if error <> "" then
                                        console.error($"Now Playing TV volume error: {error}")
                                }
                                |> Async.StartImmediate

                                let! state = renderNowPlayingWith true state
                                return! loop state
                            | Some(id, ch) ->
                                // Volume from a Homebridge fan: set its rotation speed directly, as
                                // the Adjust dial does (step: the characteristic's step x the setting).
                                let current =
                                    Climate.number state.characteristics id "RotationSpeed"
                                    |> Option.defaultValue 0.0

                                let minStep = ch.minStep |> Option.map float |> Option.defaultValue 1.0

                                let target =
                                    current + float payload.ticks * minStep * float step
                                    |> min(ch.maxValue |> Option.map float |> Option.defaultValue 100.0)
                                    |> max(ch.minValue |> Option.map float |> Option.defaultValue 0.0)

                                // Exactly as the Adjust dial: send without waiting, keep the value for
                                // optimisticWindow, and never wait in this loop (other dials queue behind it).
                                match state.client with
                                | Some client ->
                                    async {
                                        match! client.SetAccessoryCharacteristic id "RotationSpeed" (int target) with
                                        | Ok _ -> ()
                                        | Error e -> console.error($"Now Playing volume error: {e}")
                                    }
                                    |> Async.StartImmediate
                                | None -> ()

                                let key = id, "RotationSpeed"

                                let state = {
                                    state with
                                        characteristics =
                                            state.characteristics
                                            |> Map.add key {
                                                ch with
                                                    value = Some(box(int target))
                                            }
                                        optimisticUntil =
                                            state.optimisticUntil |> Map.add key (DateTime.Now + optimisticWindow)
                                }

                                let! state = renderNowPlayingWith true (showFanVolume state id (int target))
                                return! loop state
                            | None ->

                                let presses = min 20 (abs payload.ticks * step)
                                let command = if payload.ticks > 0 then "volume_up" else "volume_down"

                                for _ in 1..presses do
                                    NowPlaying.sendCommand(url, command)

                                // Show the expected volume at once (one press is one TV volume step).
                                let known =
                                    match npVolumeShown.TryGetValue event.context with
                                    | true, (volume, until) when until > DateTime.Now -> Some volume
                                    | _ ->
                                        match npInfos.TryGetValue url with
                                        | true, info -> volumeOf info
                                        | _ -> None

                                match known with
                                | Some volume ->
                                    let delta = float(if payload.ticks > 0 then presses else -presses)

                                    npVolumeShown[event.context] <-
                                        (max 0.0 (min 100.0 (volume + delta)), DateTime.Now.AddSeconds 4.0)
                                | None -> ()

                                let! state = renderNowPlayingWith true state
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

                        // An Adjust dial on a fan: Now Playing strips showing it follow at once; on a
                        // bulb's brightness: TV Status strips (cached, nothing waited for).
                        let state =
                            match Domain.tryParse<Domain.ActionSetting> payload.settings with
                            | Some {
                                       CharacteristicType = Some "Brightness"
                                   } when event.action = Domain.ActionName.Adjust -> renderTvStatus state
                            | Some {
                                       CharacteristicType = Some "RotationSpeed"
                                   } when event.action = Domain.ActionName.Adjust -> renderTvStatus state
                            | _ -> state

                        let state =
                            match Domain.tryParse<Domain.ActionSetting> payload.settings with
                            | Some {
                                       AccessoryId = Some id
                                       CharacteristicType = Some "RotationSpeed"
                                   } when event.action = Domain.ActionName.Adjust ->
                                match Climate.number state.characteristics id "RotationSpeed" with
                                | Some value -> showFanVolume state id (int value)
                                | None -> state
                            | _ -> state

                        return! loop state
                    | PluginEvent.SystemDidWakeUp ->
                        // Fake action triggered by timer to update buttons state
                        let t0 = DateTime.Now
                        let! state = updateActions(checkTickDelay state)
                        let state = outageWatch state
                        freshenerWatch state
                        freshDeviceWatch state
                        renderFreshener state
                        claudeWatch state
                        renderClaude state
                        let t1 = DateTime.Now

                        noteSupply state

                        if smartDirty || supplyDirty then
                            smartSave state

                        let t2 = DateTime.Now

                        if smartPanels.Count > 0 then
                            smartApply state agent.Value.Post
                        else
                            // The shared times (power supply, scene set) still come and go.
                            smartShare state

                        darkCheck state

                        let t3 = DateTime.Now
                        let total = (t3 - t0).TotalMilliseconds

                        match SceneStatus.takeNote() with
                        | "" -> ()
                        | n -> state.replyAgent.Post <| PluginCommand.LogMessage n

                        // A slow tick stalls everything drawn in between (scrolling titles): logged
                        // now and then.
                        if total > 150.0 && (t3 - tickSlowLogged).TotalSeconds > 20.0 then
                            tickSlowLogged <- t3

                            state.replyAgent.Post
                            <| PluginCommand.LogMessage(
                                $"Slow tick: {int total} ms (actions {int (t1 - t0).TotalMilliseconds}, save {int (t2 - t1).TotalMilliseconds}, smart {int (t3 - t2).TotalMilliseconds})"
                            )

                        return! loop state
                    | PluginEvent.Timer(_, "npdata") ->
                        npRedrawPending <- false
                        let! state = renderNowPlayingWith true state
                        return! loop state
                    | PluginEvent.Timer(_, "hbdata") ->
                        // The Homebridge poll's answer: apply it, redraw what changed.
                        let t0 = DateTime.Now
                        let! state = updateActions state
                        let t1 = DateTime.Now
                        noteSupply state

                        if smartPanels.Count > 0 then
                            smartApply state agent.Value.Post

                        let t2 = DateTime.Now
                        let total = (t2 - t0).TotalMilliseconds

                        if
                            (total > 150.0 || StreamDeck.Homebridge.Client.lastParseMs > 150.0)
                            && (t2 - tickSlowLogged).TotalSeconds > 20.0
                        then
                            tickSlowLogged <- t2

                            state.replyAgent.Post
                            <| PluginCommand.LogMessage(
                                $"Slow Homebridge update: {int total} ms (actions {int (t1 - t0).TotalMilliseconds}, smart {int (t2 - t1).TotalMilliseconds}) | last parse {int StreamDeck.Homebridge.Client.lastParseMs} ms of {StreamDeck.Homebridge.Client.lastParseBytes} bytes"
                            )

                        return! loop state
                    | PluginEvent.Timer(_, "smart") ->
                        smartSoon <- false
                        let state = ensureTimer state
                        smartApply state agent.Value.Post
                        return! loop state
                    | PluginEvent.Timer(_, "smartnoop") -> return! loop state
                    | PluginEvent.Timer(_, "outage") ->
                        outageCheckPending <- false
                        let state = outageWatch state
                        noteSupply state
                        return! loop state
                    | PluginEvent.WillAppear(event, payload) ->
                        if event.action = Domain.ActionName.SceneController then
                            sceneControllers.Add event.context |> ignore

                        if event.action = Domain.ActionName.Freshener then
                            trackFreshener event.context (payload.controller = "Encoder") payload.settings
                            renderFreshener state

                        if event.action = Domain.ActionName.Claude then
                            trackClaude event.context (payload.controller = "Encoder") payload.settings
                            renderClaude state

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
                                    acActions =
                                        if event.action = Domain.ActionName.Ac then
                                            state.acActions |> track event payload
                                        else
                                            state.acActions
                                    purifierActions =
                                        if event.action = Domain.ActionName.Purifier then
                                            state.purifierActions |> track event payload
                                        else
                                            state.purifierActions
                                    energyActions =
                                        if Domain.ActionName.isEnergy event.action then
                                            state.energyActions |> track event payload
                                        else
                                            state.energyActions
                                    tvStatusActions =
                                        if event.action = Domain.ActionName.TvStatus then
                                            state.tvStatusActions |> track event payload
                                        else
                                            state.tvStatusActions
                                    sceneActions =
                                        if Domain.ActionName.isScene event.action then
                                            state.sceneActions |> track event payload
                                        else
                                            state.sceneActions
                                    washerActions =
                                        if event.action = Domain.ActionName.Washer then
                                            state.washerActions |> track event payload
                                        else
                                            state.washerActions
                            }
                            |> ensureTimer
                            |> renderReadouts
                            |> renderDials
                            |> renderTvActions
                            |> renderAcActions
                            |> renderPurifierActions
                            |> renderSceneStatus

                        let! state = renderNowPlaying state
                        let! state = renderEnergy state
                        return! loop(state |> renderTvStatus |> renderWasher)
                    | PluginEvent.WillDisappear(event, _) ->
                        let actions = state.visibleActions |> Map.remove event.context
                        let readouts = state.readouts |> Map.remove event.context
                        let dials = state.dials |> Map.remove event.context
                        let nowPlaying = state.nowPlaying |> Map.remove event.context
                        let tvActions = state.tvActions |> Map.remove event.context
                        let acActions = state.acActions |> Map.remove event.context
                        let purifierActions = state.purifierActions |> Map.remove event.context
                        let energyActions = state.energyActions |> Map.remove event.context
                        let tvStatusActions = state.tvStatusActions |> Map.remove event.context
                        let sceneActions = state.sceneActions |> Map.remove event.context
                        let washerActions = state.washerActions |> Map.remove event.context
                        washerPrimed.Remove event.context |> ignore
                        washerDownAt.Remove event.context |> ignore
                        freshActions.Remove event.context |> ignore
                        claudeActions.Remove event.context |> ignore
                        claudeUsageUntil.Remove event.context |> ignore
                        freshPrimed.Remove event.context |> ignore
                        freshDownAt.Remove event.context |> ignore
                        SceneStatus.forget event.context
                        sceneControllers.Remove event.context |> ignore
                        scenePicks.Remove event.context |> ignore
                        scenePickDeadline.Remove event.context |> ignore
                        sceneConfirmed.Remove event.context |> ignore
                        moviePressedAt.Remove event.context |> ignore
                        moviePrimedUntil.Remove event.context |> ignore
                        NowPlaying.forgetDial event.context
                        Readout.forgetAirQuality event.context

                        let stopTimer =
                            match state.stopTimer with
                            | Some stop when
                                actions.IsEmpty
                                && readouts.IsEmpty
                                && dials.IsEmpty
                                && nowPlaying.IsEmpty
                                && tvActions.IsEmpty
                                && acActions.IsEmpty
                                && purifierActions.IsEmpty
                                && energyActions.IsEmpty
                                && tvStatusActions.IsEmpty
                                && sceneActions.IsEmpty
                                && washerActions.IsEmpty
                                && freshActions.Count = 0
                                && claudeActions.Count = 0
                                && smartPanels.Count = 0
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
                                acActions = acActions
                                acAdjusting = state.acAdjusting |> Map.remove event.context
                                acPressTurned = state.acPressTurned.Remove event.context
                                acConfirmOff = state.acConfirmOff.Remove event.context
                                acTapPending = state.acTapPending.Remove event.context
                                purifierActions = purifierActions
                                purifierPressTurned = state.purifierPressTurned.Remove event.context
                                purifierTapPending = state.purifierTapPending.Remove event.context
                                purifierKeyInfo = state.purifierKeyInfo.Remove event.context
                                energyActions = energyActions
                                tvStatusActions = tvStatusActions
                                sceneActions = sceneActions
                                washerActions = washerActions
                                stopTimer = stopTimer
                        }

                        return! loop state
                    | _ -> return! loop state
                }

            idle())
        |> Some

    agent.Value
