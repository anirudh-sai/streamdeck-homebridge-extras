/// Bathroom freshener: when to spray (a Bluetooth air freshener, through the small helper app on
/// the Mac that runs the helpers, tools/airfreshener-helper). No schedule: a spray only follows a visit that
/// ends (the light went off and the door is closed), or someone coming home.
module StreamDeck.Homebridge.Freshener

open Fable.Core
open Fable.Core.JsInterop

/// The bathroom counts as empty after this long with the light off and the door closed (so
/// closing the door behind you before the light comes on is not "empty").
let settleSeconds = 20.0
/// A visit is followed by a spray when the last one was longer ago than this...
let sprayGapSeconds = 1800.0
/// ...or when the light was on for longer than this and the humidity stayed at or under humidMax
/// (above it: a shower).
let longVisitSeconds = 300.0
let humidMax = 80.0
/// Someone home must have been off this long for its turning on to count as coming home.
let awaySeconds = 120.0
/// A spray that did not reach the freshener is tried again after this, this many times in all.
/// Recent shower turning on this long after a visit still counts for that visit.
let lateShowerSeconds = 900.0
let retrySeconds = 20.0
let maxTries = 3

/// What the rules look at; None: not known now (nothing is decided on it).
type Inputs = {
    /// Epoch seconds.
    Now: float
    Home: bool option
    Light: bool option
    DoorOpen: bool option
    Humidity: float option
    /// Recent shower's switch.
    Shower: bool option
}

type Visit = {
    /// Light-on time of the visit so far, without the stretch still running.
    LightSeconds: float
    LightSince: float option
    MaxHumidity: float option
    EmptySince: float option
}

type Pending = {
    Reason: string
    Tries: int
    NextTry: float
}

type State = {
    Visit: Visit option
    AwaySince: float option
    /// Epoch seconds of the last spray (0: none known).
    LastSpray: float
    Pending: Pending option
    /// Recent shower as last seen, and whether it turned on without a spray for it yet.
    ShowerOn: bool option
    ShowerDue: bool
    /// Epoch seconds of the last visit's end (0: none seen).
    VisitEnded: float
    /// A spray is on its way (its answer has not come yet).
    Sending: bool
}

type Step = {
    State: State
    /// Send one spray now.
    Spray: bool
    Note: string option
}

let start(lastSpray: float) = {
    Visit = None
    AwaySince = None
    LastSpray = lastSpray
    Pending = None
    ShowerOn = None
    ShowerDue = false
    VisitEnded = 0.0
    Sending = false
}

let private newVisit = {
    LightSeconds = 0.0
    LightSince = None
    MaxHumidity = None
    EmptySince = None
}

let private pend reason now =
    Some {
        Reason = reason
        Tries = 0
        NextTry = now
    }

let private minutes(seconds: float) =
    $"{round(seconds / 6.0) / 10.0} min"

/// Why the visit that just ended is followed by a spray (Ok) or not (Error).
let decide (state: State) (visit: Visit) (now: float) =
    let gap = now - state.LastSpray

    let humidity =
        match visit.MaxHumidity with
        | Some h -> $"humidity up to {h}%%"
        | None -> "humidity not known"

    let about = $"light on {minutes visit.LightSeconds}, {humidity}"

    if state.ShowerDue then
        Ok $"after a shower: {about}"
    elif state.LastSpray <= 0.0 then
        Ok $"{about}, no spray before"
    elif gap > sprayGapSeconds then
        Ok $"{about}, last spray {minutes gap} ago"
    elif
        visit.LightSeconds > longVisitSeconds
        && visit.MaxHumidity |> Option.exists(fun h -> h <= humidMax)
    then
        Ok $"long visit: {about}"
    else
        Error $"{about}, last spray {minutes gap} ago"

/// One look at the inputs.
let step (state: State) (i: Inputs) : Step =
    let notes = ResizeArray<string>()

    // Someone home: off long enough, then on.
    let state =
        match i.Home with
        | Some false ->
            if state.Pending.IsSome then
                notes.Add "no one home, spray dropped"

            {
                state with
                    AwaySince = state.AwaySince |> Option.orElse(Some i.Now)
                    Pending = None
            }
        | Some true ->
            match state.AwaySince with
            | Some since when i.Now - since >= awaySeconds ->
                notes.Add "someone came home"

                {
                    state with
                        AwaySince = None
                        Pending = pend "someone came home" i.Now
                }
            | _ -> { state with AwaySince = None }
        | None -> state

    // Recent shower: one spray each time it turns on (off again: too late for one).
    let state =
        match i.Shower with
        | None -> state
        | Some on -> {
            state with
                ShowerOn = Some on
                ShowerDue = on && (state.ShowerDue || state.ShowerOn = Some false)
          }

    // The visit: starts with the light on, ends once the light is off and the door closed.
    let state =
        match i.Light, state.Visit with
        | Some true, visit ->
            let v = visit |> Option.defaultValue newVisit

            let highest =
                match v.MaxHumidity, i.Humidity with
                | Some a, Some b -> Some(max a b)
                | a, b -> a |> Option.orElse b

            {
                state with
                    Visit =
                        Some {
                            v with
                                LightSince = v.LightSince |> Option.orElse(Some i.Now)
                                MaxHumidity = highest
                                EmptySince = None
                        }
                    // Someone is in there: a spray still waiting is for once they have left (a
                    // coming home), or dropped (the new visit decides again).
                    Pending =
                        state.Pending
                        |> Option.filter(fun p -> p.Reason = "someone came home")
            }
        | Some false, Some v ->
            let v = {
                v with
                    LightSeconds =
                        v.LightSeconds
                        + (v.LightSince
                           |> Option.map(fun s -> i.Now - s)
                           |> Option.defaultValue 0.0)
                    LightSince = None
                    // Steam reaches the sensor late.
                    MaxHumidity =
                        match v.MaxHumidity, i.Humidity with
                        | Some a, Some b -> Some(max a b)
                        | a, b -> a |> Option.orElse b
            }

            match i.DoorOpen with
            | Some false ->
                let since = v.EmptySince |> Option.defaultValue i.Now

                if i.Now - since < settleSeconds then
                    {
                        state with
                            Visit = Some { v with EmptySince = Some since }
                    }
                else
                    let decision = decide state v i.Now

                    let state = {
                        state with
                            Visit = None
                            VisitEnded = i.Now
                            ShowerDue = false
                    }

                    match i.Home, decision with
                    | Some true, Ok why ->
                        notes.Add $"empty -> spray ({why})"

                        {
                            state with
                                Pending = pend "visit over" i.Now
                        }
                    | Some true, Error why ->
                        notes.Add $"empty, no spray ({why})"
                        state
                    | _ ->
                        notes.Add "empty, no spray (no one home)"
                        state
            | _ -> {
                state with
                    Visit = Some { v with EmptySince = None }
              }
        // The shower noticed only after the visit: a spray now, unless that visit got one.
        | Some false, None when state.ShowerDue && i.DoorOpen = Some false && i.Home = Some true ->
            let state = { state with ShowerDue = false }

            if
                state.Pending.IsNone
                && not state.Sending
                && state.VisitEnded > 0.0
                && i.Now - state.VisitEnded < lateShowerSeconds
                && state.LastSpray < state.VisitEnded
            then
                notes.Add "after a shower -> spray"

                {
                    state with
                        Pending = pend "visit over" i.Now
                }
            else
                state
        | _ -> state

    // A spray that is due: only while someone is home, the light is off and no visit is running.
    let ready =
        i.Home = Some true
        && i.Light = Some false
        && state.Visit.IsNone
        && not state.Sending
        // After a visit the door must still be closed (open: someone going in again).
        && match state.Pending with
           | Some p ->
               i.Now >= p.NextTry
               && (p.Reason <> "visit over" || i.DoorOpen = Some false)
           | None -> false

    {
        State = if ready then { state with Sending = true } else state
        Spray = ready
        Note =
            if notes.Count > 0 then
                Some(String.concat "; " notes)
            else
                None
    }

/// The answer to a spray. sent: the command went out (whether or not it was acknowledged), so it
/// is never sent twice.
let answered (state: State) (now: float) (sent: bool) =
    let state = { state with Sending = false }

    if sent then
        {
            state with
                LastSpray = now
                Pending = None
        }
    else
        {
            state with
                Pending =
                    state.Pending
                    |> Option.bind(fun p ->
                        if p.Tries + 1 >= maxTries then
                            None
                        else
                            Some {
                                p with
                                    Tries = p.Tries + 1
                                    NextTry = now + retrySeconds
                            })
        }

/// Whether to carry out another Stream Deck's ask (all epoch ms): newer than the last one done
/// here, and not over 20 s old, so it never sprays late.
let takesAsk (lastDone: float) (ask: float) (now: float) =
    ask > lastDone && abs(now - ask) < 20000.0

[<Import("spray", "./FreshenerClient.js")>]
let private sprayJs() : JS.Promise<obj> = jsNative

/// Asks the helper app for one spray: whether the command went out, and what it said.
let spray() : Async<bool * string> =
    async {
        let! result = sprayJs() |> Async.AwaitPromise
        return result?sent, result?text
    }

[<Import("resetRefill", "./FreshenerClient.js")>]
let private resetRefillJs() : JS.Promise<obj> = jsNative

/// Tells the freshener a new refill is in: its answer.
let resetRefill() : Async<string> =
    async {
        let! result = resetRefillJs() |> Async.AwaitPromise
        return result?text
    }

/// The freshener's own readings, as the helper app last read them.
type Device = {
    BatteryMv: int
    /// Its built-in timer, in minutes (0: off, as it should be).
    TimerMin: int
    /// Epoch seconds.
    ReadAt: float
}

[<Import("deviceInfo", "./FreshenerClient.js")>]
let private deviceJs(read: bool) : JS.Promise<obj> = jsNative

let deviceInfo(read: bool) : Async<Device option> =
    async {
        let! d = deviceJs read |> Async.AwaitPromise

        return
            if isNull d then
                None
            else
                Some {
                    BatteryMv = d?batteryMv
                    TimerMin = d?timerMin
                    ReadAt = d?readAt
                }
    }

/// Under this the freshener confirms a spray without spraying.
let deadMv = 2400
let lowMv = 2500

/// Battery percent of what the freshener can use, from its two AA cells' voltage (an alkaline
/// discharge curve down to deadMv, as worked out by github.com/ov1d1u/godrej_aer).
let batteryPercent(mv: int) =
    [
        3100, 100
        3000, 95
        2900, 91
        2800, 86
        2700, 78
        2600, 57
        2500, 29
        2450, 14
        2400, 0
    ]
    |> List.pairwise
    |> List.tryFind(fun (_, (low, _)) -> mv >= low)
    |> function
        | Some((high, highPct), (low, lowPct)) ->
            min
                100
                (int(
                    round(
                        float lowPct
                        + float(highPct - lowPct) * float(mv - low) / float(high - low)
                    )
                ))
        | None -> 0

/// A line that stays while something needs doing.
let warning(device: Device option) =
    match device with
    | Some d when d.BatteryMv < deadMv -> Some("Replace batteries", "bad")
    | Some d when d.BatteryMv <= lowMv -> Some("Battery low", "warn")
    | Some d when d.TimerMin > 0 -> Some($"Timer on: {d.TimerMin} min", "warn")
    | _ -> None

/// What a Freshener key or dial shows (drawn by FreshenerCanvas.js).
type Model = {
    Title: string
    /// Epoch seconds (0: none known), and whole minutes since (-1: none known).
    LastSpray: float
    AgoMin: int
    Reason: string
    Busy: bool
    Note: string
    /// "good", "warn", "bad", "accent" or "grey".
    NoteTone: string
    /// Percent (-1: not known), and "good", "warn" or "bad".
    Battery: int
    BatteryTone: string
}

let model (title: string) (state: State) (device: Device option) (reason: string) (note: string * string) (now: float) =
    let text, tone =
        match note, warning device with
        | ("", _), Some warning -> warning
        | ("", _), None when state.Visit.IsSome -> "Bathroom in use", "accent"
        | other, _ -> other

    {
        Title = title
        LastSpray = state.LastSpray
        AgoMin =
            if state.LastSpray > 0.0 then
                int(max 0.0 (now - state.LastSpray) / 60.0)
            else
                -1
        Reason = reason
        Busy = state.Sending
        Note = text
        NoteTone = tone
        Battery =
            device
            |> Option.map(fun d -> batteryPercent d.BatteryMv)
            |> Option.defaultValue -1
        BatteryTone =
            match device with
            | Some d when d.BatteryMv < deadMv -> "bad"
            | Some d when d.BatteryMv <= lowMv -> "warn"
            | _ -> "good"
    }

[<Import("signature", "./FreshenerCanvas.js")>]
let signature(model: Model) : string = jsNative

[<Import("renderDial", "./FreshenerCanvas.js")>]
let renderDial(model: Model) : string = jsNative

[<Import("renderKey", "./FreshenerCanvas.js")>]
let renderKey(model: Model) : string = jsNative
