/// Scene Status: shows the scene that is set and whether setting it worked, from the dummy
/// switches a scene dispatcher runs on (one stateful switch per scene, a "scene is set" switch,
/// a lock held while a scene is being set, a trigger), plus power (energy saver names during
/// a power cut), Movie Mode and the bedroom lights. A tap after a failure retries.
module StreamDeck.Homebridge.SceneStatus

open System
open Fable.Core
open Fable.Core.JsInterop
open StreamDeck.Homebridge

/// The lock may be on this long while a scene is being set before it counts as stuck.
let lockGrace = TimeSpan.FromSeconds 30.0
/// The lock and "scene is set" both on, or a scene on without "scene is set": failed after this
/// (they overlap briefly while a scene finishes).
let mismatchGrace = TimeSpan.FromSeconds 10.0
/// After a retry fires the trigger: shown as retrying until the lock comes on, or this passes.
let retryWindow = TimeSpan.FromSeconds 20.0
/// Two scene switches on together: an error only after this (setting a scene turns the new
/// one on before the scene logic turns the old one off).
let multiGrace = TimeSpan.FromSeconds 5.0
/// A failed retry is shown this long.
let retryFailedShown = TimeSpan.FromSeconds 15.0
/// After the scene switches change with no sign of the scene logic running (it may have run
/// entirely between two polls), "scene is set" is trusted after this.
let settleGrace = TimeSpan.FromSeconds 15.0

/// What the plugin has seen of one action's switches over time (only it knows how long the
/// lock has been on). Kept per action, outside the agent state.
type Tracking() =
    member val Started = false with get, set
    member val LockSince: DateTime option = None with get, set
    member val MismatchSince: DateTime option = None with get, set
    /// Since when more than one scene switch has been on.
    member val MultiSince: DateTime option = None with get, set
    /// The scene switch that came on last: shown while more than one is on.
    member val NewScene = "" with get, set
    /// When "scene is set" came on. DateTime.MinValue: it was already on when the plugin started.
    member val SetSince: DateTime option = None with get, set
    /// The scene switch that was on at the last poll: a new one restarts SetSince.
    member val LastScene = "" with get, set
    /// The scene and Movie Mode switches that were on at the last poll.
    member val LastSwitches = "" with get, set
    /// The scene switches changed: shown as setting until the switches confirm it.
    member val PendingSince: DateTime option = None with get, set
    /// Since the change, the scene logic was seen running (lock or trigger on, or "scene is set" off).
    member val PendingRan = false with get, set
    member val TriggerSeen = DateTime.MinValue with get, set
    /// A retry is clearing the lock and "scene is set" (before firing the trigger).
    member val Clearing = false with get, set
    member val RetryUntil = DateTime.MinValue with get, set
    member val RetryFailedUntil = DateTime.MinValue with get, set

let private trackings = Collections.Generic.Dictionary<string, Tracking>()

let tracking(context: string) =
    match trackings.TryGetValue context with
    | true, t -> t
    | _ ->
        let t = Tracking()
        trackings[context] <- t
        t

let forget(context: string) =
    trackings.Remove context |> ignore

let config(setting: Domain.ActionSetting) =
    setting.Scene |> Option.defaultValue Domain.emptySceneConfig

let isOn (characteristics: Climate.Characteristics) (id: string option) =
    id
    |> Option.bind(fun id -> Climate.number characteristics id "On" |> Option.map(fun v -> v = 1.0))

/// Auto On: "on" while its lock is locked (or its switch is on), "off" when not, "" unset.
let autoOnOf (characteristics: Climate.Characteristics) (cfg: Domain.SceneConfig) =
    match cfg.AutoOnId with
    | Some id ->
        match Climate.number characteristics id "LockCurrentState" with
        | Some 1.0 -> "on"
        | Some _ -> "off"
        | None ->
            match Climate.number characteristics id "On" with
            | Some 1.0 -> "on"
            | Some _ -> "off"
            | None -> ""
    | None -> ""

/// "day", "night" or "" (neither switch on, or not set up).
let daypartOf (characteristics: Climate.Characteristics) (cfg: Domain.SceneConfig) =
    if isOn characteristics cfg.DayId = Some true then
        "day"
    elif isOn characteristics cfg.NightId = Some true then
        "night"
    else
        ""

let private blank(text: string option) =
    text |> Option.forall(fun t -> t.Trim() = "")

/// The name to show for a scene: its energy saver name during a power cut, else its name,
/// else the switch's own name.
let private nameOf (serviceNames: Map<string, string>) (powerCut: bool) (entry: Domain.SceneEntry) =
    if powerCut && not(blank entry.SaverName) then
        entry.SaverName.Value.Trim()
    elif not(blank entry.Name) then
        entry.Name.Value.Trim()
    else
        serviceNames |> Map.tryFind entry.Id |> Option.defaultValue "Scene"

let private ago (since: DateTime) (now: DateTime) =
    let minutes = int (now - since).TotalMinutes

    if minutes < 1 then "Set just now"
    elif minutes < 60 then $"Set {minutes} min ago"
    elif minutes < 24 * 60 then $"Set {minutes / 60}h ago"
    else ""

type View = {
    status: string
    label: string
    title: string
    name: string
    sub: string
    subTone: string
    saver: bool
    bedroom: string
    /// Sleep mode is on (a moon in the top corner).
    sleep: bool
    /// The wake-up: "set" (a sunrise in the top corner), "unset" or "" (not configured).
    wake: string
    /// Work from Home is on (a briefcase in the top corner).
    wfh: bool
    /// Monitor priority: "on" (a monitor), "off" (a greyed, slashed monitor) or "" (not set up).
    monitor: string
    /// Movie Mode is on (a film strip in the top corner).
    movie: bool
    /// The album glow switch is on (music notes in the top corner).
    glow: bool
    /// Auto On: "on" (a green lock), "off" (a red open lock) or "" (not configured).
    autoOn: string
    /// "day" | "night" | "": a DAY / NIGHT chip.
    daypart: string
}

// When the scene was set, kept across plugin reloads (the browser page's storage): a reload
// shows the same time rather than restarting it. Per scene setup: the switches then on, and when.
[<Emit("(function (k) { try { return localStorage.getItem(k) || ''; } catch (e) { return ''; } })($0)")>]
let private loadText(key: string) : string = jsNative

[<Emit("(function (k, v) { try { localStorage.setItem(k, v); } catch (e) {} })($0, $1)")>]
let private saveText (key: string) (value: string) : unit = jsNative

[<Emit("new Date($0)")>]
let private ofEpochMs(ms: float) : DateTime = jsNative

[<Emit("($0).getTime()")>]
let private epochMs(time: DateTime) : float = jsNative

let private savedSet(key: string) =
    match loadText key with
    | "" -> None
    | text ->
        match text.LastIndexOf '@' with
        | -1 -> None
        | i ->
            match Double.TryParse(text.Substring(i + 1)) with
            | true, ms -> Some(text.Substring(0, i), ofEpochMs ms)
            | _ -> None

/// When the scene was set, shared by every Stream Deck through the helper: per scene setup
/// (the same key as the saved one), the switches then on and when (epoch ms). The newest
/// one wins, so a Stream Deck that was off or just started takes the time from the others.
let private sharedSet =
    System.Collections.Generic.Dictionary<string, string * float>()

let private mySet = System.Collections.Generic.Dictionary<string, string * float>()

/// A time another Stream Deck shared (from the helper).
let adoptShared (key: string) (value: string) (ms: float) =
    sharedSet[key] <- (value, ms)

/// This Stream Deck's times, to share: key, switches, epoch ms.
let toShare() = [ for KeyValue(key, (value, ms)) in mySet -> key, value, ms ]

/// A line for the log, once (what a reload restored).
let mutable private note = ""

let takeNote() =
    let n = note
    note <- ""
    n

/// Updates the tracking from the switches and works out what to show.
let evaluate
    (characteristics: Climate.Characteristics)
    (serviceNames: Map<string, string>)
    (setting: Domain.ActionSetting)
    (track: Tracking)
    (stale: bool)
    (now: DateTime)
    =
    let cfg = config setting

    let on id =
        isOn characteristics id

    let scenesOn = cfg.Scenes |> Array.filter(fun s -> on(Some s.Id) = Some true)
    // Homebridge has answered for the scene switches (right after a reload it may not have):
    // only then do the switches count as seen, so a reload is not taken for a change.
    let loaded = cfg.Scenes |> Array.exists(fun s -> (on(Some s.Id)).IsSome)
    let locked = on cfg.ExecutingId = Some true
    // Without a "scene is set" switch, a scene that is on counts as set.
    let isSet = on cfg.SetId |> Option.defaultValue true
    let powerCut = on cfg.SupplyId = Some false
    let movie = cfg.Movie |> Option.filter(fun m -> on(Some m.Id) = Some true)

    let since (current: DateTime option) (condition: bool) =
        if condition then
            Some(current |> Option.defaultValue now)
        else
            None

    if locked then
        track.Clearing <- false
        track.RetryUntil <- DateTime.MinValue

    track.LockSince <- since track.LockSince locked
    track.MultiSince <- since track.MultiSince (scenesOn.Length > 1)
    track.MismatchSince <- since track.MismatchSince (scenesOn.Length > 0 && not isSet && not locked)

    let sceneId =
        scenesOn
        |> Array.tryHead
        |> Option.map(fun s -> s.Id)
        |> Option.defaultValue ""

    let sameScene = sceneId = track.LastScene
    track.LastScene <- sceneId

    let triggerOn = on cfg.TriggerId = Some true

    // Any change of the scene switches (Movie Mode included) needs confirming: setting until the
    // scene logic has run and "scene is set" is on with the lock off.
    let switches =
        String.Join(",", scenesOn |> Array.map(fun s -> s.Id))
        + "|"
        + (movie |> Option.map(fun m -> m.Id) |> Option.defaultValue "")

    if track.Started && switches <> track.LastSwitches && scenesOn.Length > 0 then
        track.PendingSince <- Some now
        track.PendingRan <- false

        let before = (track.LastSwitches.Split '|').[0].Split ','

        match scenesOn |> Array.tryFind(fun s -> not(Array.contains s.Id before)) with
        | Some s -> track.NewScene <- s.Id
        | None -> ()

    track.LastSwitches <- switches

    match track.PendingSince with
    | Some since ->
        if locked || triggerOn || not isSet then
            track.PendingRan <- true

        let confirmed = isSet && not locked && not triggerOn

        if
            scenesOn.Length = 0
            || confirmed && (track.PendingRan || now - since > settleGrace)
        then
            track.PendingSince <- None
    | None -> ()

    let pending = track.PendingSince.IsSome

    let savedKey =
        "sceneSet:" + String.Join(",", cfg.Scenes |> Array.map(fun s -> s.Id))

    track.SetSince <-
        if scenesOn.Length > 0 && isSet && not locked && not pending then
            match track.SetSince with
            | Some t when sameScene -> Some t
            | _ when not track.Started ->
                // Just started: the time kept from before, if the same switches are on.
                match savedSet savedKey with
                | Some(saved, t) when saved = switches ->
                    note <- $"Scene Status: set time kept from before the reload ({ago t now})"
                    Some t
                | _ ->
                    note <- "Scene Status: no set time kept from before (shown once the scene changes)"
                    Some DateTime.MinValue
            | _ -> Some now
        else
            None

    // A newer time for the same switches from another Stream Deck (or one known when this
    // one is not): taken.
    track.SetSince <-
        match track.SetSince, sharedSet.TryGetValue savedKey with
        | Some t, (true, (value, ms)) when value = switches && ms > epochMs t -> Some(ofEpochMs ms)
        | since, _ -> since

    match track.SetSince with
    | Some t when t > DateTime.MinValue ->
        let value = switches + "@" + string(epochMs t)
        mySet[savedKey] <- (switches, epochMs t)

        if loadText savedKey <> value then
            saveText savedKey value
    | _ -> ()

    if triggerOn then
        track.TriggerSeen <- now

    track.Started <- track.Started || loaded

    let title =
        setting.Label
        |> Option.filter(fun l -> l.Trim() <> "")
        |> Option.defaultValue "Scene"

    let bedroom =
        match on cfg.BedroomOffId with
        | Some true -> "off"
        | Some false -> "on"
        | None -> ""

    // With two scene switches on (the new one, before the old one goes off): the new one.
    let current =
        scenesOn
        |> Array.tryFind(fun s -> s.Id = track.NewScene)
        |> Option.orElse(Array.tryHead scenesOn)

    let shown =
        match movie, current with
        | Some m, _ -> Some m
        | None, Some s -> Some s
        | None, None -> None

    let name =
        shown
        |> Option.map(nameOf serviceNames powerCut)
        |> Option.defaultValue ""

    // Movie Mode names the scene underneath it in grey.
    let note =
        match movie, current with
        | Some _, Some s -> "Scene: " + nameOf serviceNames powerCut s
        | _ ->
            match track.SetSince with
            | Some t when t > DateTime.MinValue -> ago t now
            | _ -> ""

    let sleep = on cfg.SleepId = Some true

    let wake =
        match on cfg.WakeId with
        | Some true -> "set"
        | Some false -> "unset"
        | None -> ""

    let view status label sub tone = {
        status = status
        label = label
        title = title
        name = name
        sub = sub
        subTone = tone
        saver = powerCut
        bedroom = bedroom
        sleep = sleep
        wake = wake
        wfh = on cfg.WfhId = Some true
        monitor =
            match on cfg.MonitorId with
            | Some true -> "on"
            | Some false -> "off"
            | None -> ""
        movie = movie.IsSome
        glow = on cfg.AlbumLightId = Some true
        autoOn = autoOnOf characteristics cfg
        daypart = daypartOf characteristics cfg
    }

    let lockAge =
        track.LockSince
        |> Option.map(fun t -> now - t)
        |> Option.defaultValue TimeSpan.Zero

    if cfg.Scenes.Length = 0 then
        view "setup" "" "Pick the scene switches" "grey"
    elif stale then
        view "off" "OFFLINE" "Homebridge not answering" "grey"
    elif track.RetryFailedUntil > now then
        view "fail" "FAILED" "Retry failed · tap to try again" "red"
    elif track.Clearing || track.RetryUntil > now then
        view "busy" "RETRYING" "Retrying…" "blue"
    elif
        scenesOn.Length > 1
        && track.MultiSince |> Option.exists(fun t -> now - t > multiGrace)
    then
        view "fail" "ERROR" $"{scenesOn.Length} scenes on · tap to retry" "red"
    elif scenesOn.Length > 1 then
        view "busy" "SETTING" "Setting scene…" "blue"
    elif locked then
        if lockAge > lockGrace || (isSet && lockAge > mismatchGrace) then
            view "fail" "FAILED" "Stuck setting · tap to retry" "red"
        else
            view "busy" "SETTING" "Setting scene…" "blue"
    elif now - track.TriggerSeen < TimeSpan.FromSeconds 5.0 then
        view "busy" "SETTING" "Setting scene…" "blue"
    elif scenesOn.Length = 1 && not isSet then
        match track.MismatchSince with
        | Some t when now - t > mismatchGrace -> view "fail" "FAILED" "Not confirmed · tap to retry" "red"
        | _ -> view "busy" "SETTING" "Setting scene…" "blue"
    elif pending then
        view "busy" "SETTING" "Setting scene…" "blue"
    // No scene: sleep mode, or no wake-up set, is the state shown.
    elif scenesOn.Length = 0 && sleep then
        {
            view "sleep" "SLEEP" "" "grey" with
                name = "Sleep Mode"
        }
    elif scenesOn.Length = 0 && wake = "unset" then
        {
            view "warn" "NO ALARM" "" "grey" with
                name = "Wake-up not set"
        }
    elif scenesOn.Length = 0 then
        view "warn" "NO SCENE" "No scene switch is on" "grey"
    else
        view "set" "SET" note "grey"

/// A tap retries only after a failure (not while offline).
let canRetry(view: View) =
    view.status = "fail"

// Scene Controller -----------------------------------------------------------------------

/// What one Scene Controller button shows (drawn by renderControlKey / renderControlDial).
type ControlModel = {
    kind: string
    title: string
    name: string
    active: bool
    status: string
    label: string
    saver: bool
    bedroom: string
    /// The album glow switch: "on", "off" or "" (none set up).
    album: string
    locked: bool
    isSet: bool
    index: int
    count: int
    hint: string
    sleep: bool
    wake: string
    wfh: bool
    monitor: string
    autoOn: string
    daypart: string
}

let private emptyControl = {
    kind = "setup"
    title = ""
    name = ""
    active = false
    status = "off"
    label = ""
    saver = false
    bedroom = ""
    album = ""
    locked = false
    isSet = false
    index = 0
    count = 0
    hint = ""
    sleep = false
    wake = ""
    wfh = false
    monitor = ""
    autoOn = ""
    daypart = ""
}

let private titleOr (label: string option) (fallback: string) =
    label
    |> Option.filter(fun l -> l.Trim() <> "")
    |> Option.defaultValue fallback

/// The name shown for a scene now (its energy saver name during a power cut).
let sceneName
    (characteristics: Climate.Characteristics)
    (serviceNames: Map<string, string>)
    (cfg: Domain.SceneConfig)
    (entry: Domain.SceneEntry)
    =
    nameOf serviceNames (isOn characteristics cfg.SupplyId = Some false) entry

/// What a Scene Controller picker steps through: the bedroom lights first (when set up),
/// then the scenes ("bedroom", "scene:<id>").
let pickItems(cfg: Domain.SceneConfig) = [|
    if cfg.BedroomOffId.IsSome then
        "bedroom"
    for s in cfg.Scenes do
        "scene:" + s.Id
    // The album glow on the table light, on or off (its switch in the scene setup).
    if cfg.AlbumLightId.IsSome then
        "album"
    // Reset the current scene (runs the scene logic again), last.
    if cfg.TriggerId.IsSome then
        "resetscene"
|]

/// What the picker offers now: while the scene logic runs (Executing on) only the album glow,
/// resetting the scene and resetting the scene logic (the lock, scene set and the trigger off);
/// otherwise every item, with Reset scene logic last while Scene is set is off.
let pickItemsFor (characteristics: Climate.Characteristics) (cfg: Domain.SceneConfig) =
    if isOn characteristics cfg.ExecutingId = Some true then
        [|
            if cfg.AlbumLightId.IsSome then
                "album"
            if cfg.TriggerId.IsSome then
                "resetscene"
            "resetlogic"
        |]
    elif cfg.SetId.IsSome && isOn characteristics cfg.SetId = Some false then
        Array.append (pickItems cfg) [| "resetlogic" |]
    else
        pickItems cfg

/// The scene switch that is on, as an index into pickItems.
let currentIndex (characteristics: Climate.Characteristics) (cfg: Domain.SceneConfig) =
    pickItems cfg
    |> Array.tryFindIndex(fun item ->
        item.StartsWith "scene:"
        && isOn characteristics (Some(item.Substring 6)) = Some true)

/// A Scene Controller button doing one thing: control is scene:<id>, movie, bedroom, album or reset.
let controlModel
    (characteristics: Climate.Characteristics)
    (serviceNames: Map<string, string>)
    (cfg: Domain.SceneConfig)
    (view: View)
    (label: string option)
    (control: string)
    =
    let on id =
        isOn characteristics id

    let powerCut = on cfg.SupplyId = Some false

    let sceneButton (kind: string) (entry: Domain.SceneEntry) (fallback: string) =
        let active = on(Some entry.Id) = Some true

        {
            emptyControl with
                kind = kind
                title = titleOr label fallback
                name = nameOf serviceNames powerCut entry
                active = active
                status = if active then view.status else "off"
                label =
                    if active then
                        (if kind = "movie" then "ON" else view.label)
                    else
                        ""
                saver = powerCut
                hint =
                    if kind = "movie" then
                        (if active then "Tap to turn off" else "Double tap or hold")
                    elif active then
                        ""
                    else
                        "Tap to set"
        }

    if cfg.Scenes.Length = 0 then
        {
            emptyControl with
                title = titleOr label "Scene"
                hint = "Set up the scenes"
        }
    elif control.StartsWith "scene:" then
        let id = control.Substring 6

        match cfg.Scenes |> Array.tryFind(fun s -> s.Id = id) with
        | Some entry -> sceneButton "scene" entry "Scene"
        | None -> {
            emptyControl with
                title = titleOr label "Scene"
                hint = "Scene not in the setup"
          }
    elif control = "movie" then
        match cfg.Movie with
        | Some entry -> sceneButton "movie" entry "Movie"
        | None -> {
            emptyControl with
                title = titleOr label "Movie"
                hint = "No Movie Mode switch"
          }
    elif control = "bedroom" then
        let bedroom =
            match on cfg.BedroomOffId with
            | Some true -> "off"
            | Some false -> "on"
            | None -> ""

        {
            emptyControl with
                kind = "bedroom"
                title = titleOr label "Bedroom"
                bedroom = bedroom
                hint =
                    match bedroom with
                    | "on" -> "Lights are on"
                    | "off" -> "Lights are off"
                    | _ -> "Pick Bedroom off"
        }
    elif control = "album" then
        let album =
            match on cfg.AlbumLightId with
            | Some true -> "on"
            | Some false -> "off"
            | None -> ""

        {
            emptyControl with
                kind = "album"
                title = titleOr label "Album glow"
                album = album
                hint =
                    match album with
                    | "on" -> "Glow is on"
                    | "off" -> "Glow is off"
                    | _ when cfg.AlbumLightId.IsNone -> "Pick Album colours"
                    | _ -> ""
        }
    else
        {
            emptyControl with
                kind = "reset"
                title = titleOr label "Reset"
                locked = on cfg.ExecutingId = Some true
                isSet = on cfg.SetId = Some true
                status = view.status
                hint = "Tap to clear the lock"
        }

/// A Scene Controller picking a scene (a dial turned, or a Dynamic key pressed).
let pickModel
    (characteristics: Climate.Characteristics)
    (serviceNames: Map<string, string>)
    (cfg: Domain.SceneConfig)
    (index: int)
    (hint: string)
    =
    let items = pickItemsFor characteristics cfg
    let item = items[index % items.Length]

    let name =
        if item = "bedroom" then
            match isOn characteristics cfg.BedroomOffId with
            // What setting it does (the Bedroom Off switch is on while the lights are off).
            | Some true -> "Bedroom on"
            | _ -> "Bedroom off"
        elif item = "album" then
            // What picking it does.
            match isOn characteristics cfg.AlbumLightId with
            | Some true -> "Album glow off"
            | _ -> "Album glow on"
        elif item = "resetscene" then
            if isOn characteristics cfg.SleepId = Some true then
                "Reset bedtime"
            else
                "Reset scene"
        elif item = "resetlogic" then
            "Reset scene logic"
        else
            cfg.Scenes
            |> Array.tryFind(fun s -> "scene:" + s.Id = item)
            |> Option.map(sceneName characteristics serviceNames cfg)
            |> Option.defaultValue ""

    {
        emptyControl with
            kind = "pick"
            title =
                if isOn characteristics cfg.ExecutingId = Some true then
                    "Scene setting"
                else
                    "Pick a scene"
            name = name
            index = index % items.Length
            count = items.Length
            hint = hint
    }

[<Import("controlSignature", "./SceneStatusCanvas.js")>]
let controlSignature(model: ControlModel) : string = jsNative

[<Import("renderControlDial", "./SceneStatusCanvas.js")>]
let renderControlDial(model: ControlModel) : string = jsNative

[<Import("renderControlKey", "./SceneStatusCanvas.js")>]
let renderControlKey(model: ControlModel) : string = jsNative

[<Import("signature", "./SceneStatusCanvas.js")>]
let signature(model: View) : string = jsNative

[<Import("renderDial", "./SceneStatusCanvas.js")>]
let renderDial(model: View) : string = jsNative

[<Import("renderKey", "./SceneStatusCanvas.js")>]
let renderKey(model: View) : string = jsNative

// Table light ---------------------------------------------------------------------------

/// The Tapo lights the helper reads, and the looks saved for each (by scene switch id).
type Lights = {
    Lights: (string * string)[]
    Looks: Map<string, string[]>
}

[<Import("fetchLights", "./TableLight.js")>]
let private fetchLightsJs(helperUrl: string) : JS.Promise<obj> = jsNative

[<Import("learnLook", "./TableLight.js")>]
let private learnLookJs(helperUrl: string, light: string, look: string) : JS.Promise<string> = jsNative

[<Import("applyLook", "./TableLight.js")>]
let private applyLookJs(helperUrl: string, light: string, look: string) : JS.Promise<string> = jsNative

[<Emit("Object.keys($0 || {})")>]
let private keysOf(o: obj) : string[] = jsNative

let fetchLights(helperUrl: string) : Async<Result<Lights, string>> =
    async {
        let! result = fetchLightsJs helperUrl |> Async.AwaitPromise
        let error: obj = result?error

        match error with
        | :? string as e when e <> "" -> return Error e
        | _ ->
            let lights: obj[] = result?lights
            let looks: obj = result?looks

            return
                Ok {
                    Lights = lights |> Array.map(fun l -> (l?id: string), (l?name: string))
                    Looks =
                        keysOf looks
                        |> Array.map(fun k -> k, (looks?(k): string[]))
                        |> Map.ofArray
                }
    }

/// "" when saved, else why not.
let learnLook (helperUrl: string) (light: string) (look: string) : Async<string> =
    learnLookJs(helperUrl, light, look) |> Async.AwaitPromise

[<Import("postAuto", "./TableLight.js")>]
let private postAutoJs(helperUrl: string, setup: string) : JS.Promise<string> = jsNative

/// Hands the table light setup to the helper, which runs it by itself: "" or an error.
let postAuto (helperUrl: string) (setup: string) : Async<string> =
    postAutoJs(helperUrl, setup) |> Async.AwaitPromise

/// "set", "off", "none" or an error.
let applyLook (helperUrl: string) (light: string) (look: string) : Async<string> =
    applyLookJs(helperUrl, light, look) |> Async.AwaitPromise

/// Whether an accessory is on or detecting (a switch, outlet, light, occupancy or motion sensor).
let isActive (characteristics: Climate.Characteristics) (id: string) =
    [ "On"; "OccupancyDetected"; "MotionDetected"; "Active" ]
    |> List.tryPick(fun c -> Climate.number characteristics id c)
    |> Option.map(fun v -> v > 0.0)

/// The scene whose look the table light should take now, if every condition holds: one scene
/// on and set, not executing, mains power on, the needed accessories on and the others off.
let tableScene (characteristics: Climate.Characteristics) (cfg: Domain.SceneConfig) =
    let on = isOn characteristics
    let scenesOn = cfg.Scenes |> Array.filter(fun s -> on(Some s.Id) = Some true)

    let conditions =
        scenesOn.Length = 1
        && on cfg.SetId <> Some false
        && on cfg.ExecutingId <> Some true
        && on cfg.SupplyId <> Some false
        && (cfg.TableNeedOn
            |> Option.defaultValue [||]
            |> Array.forall(fun id -> isActive characteristics id = Some true))
        && (cfg.TableNeedOff
            |> Option.defaultValue [||]
            |> Array.forall(fun id -> isActive characteristics id = Some false))

    if conditions then Some scenesOn[0] else None
