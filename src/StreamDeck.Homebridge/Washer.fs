/// A washer, as homebridge-samsung-washer-local serves it: Homebridge UI's API drops the
/// plugin's custom values (stage, course, progress), so they come from its read-only status
/// JSON (http://<homebridge host>:8582/status). Drain/Spin is sent through its HomeKit switch.
module StreamDeck.Homebridge.Washer

open Fable.Core
open Fable.Core.JsInterop

type Status = {
    Name: string
    Connected: bool
    State: string
    Running: bool
    Done: bool
    Paused: bool
    Stage: string option
    Stages: string[]
    ProgressPct: int option
    RemainingMin: int option
    Course: string option
    Power: string option
    RemoteControl: bool
    DrainRunning: bool
    AllowWrites: bool
    /// The Homebridge name of the Drain/Spin switch.
    DrainService: string option
    /// Its Running switch: off pauses, on resumes (or starts the selected course when idle).
    RunningService: string option
    /// Washes left before the washer asks for a drum clean (0: due now).
    WashesUntilClean: int option
    /// Energy this month (kWh), its cost and currency symbol (washer plugin 0.4.0).
    MonthKWh: float option
    MonthCost: float option
    Currency: string
    /// Cycles in the last 7 days and the most used course, counted by the washer plugin.
    Last7Days: int option
    MostUsed: string option
    /// Maintenance page: washes since the last drum clean, the washer's target, the last clean.
    WashesSince: int option
    CleanEvery: int option
    LastClean: string option
    /// Energy page: when this month's count started (ms), lifetime energy and water, live watts.
    MonthSince: float option
    LifetimeKWh: float option
    WaterLitres: float option
    Watts: float option
    /// Today's energy, the last wash's (kWh) and the last 24 hours (Wh, oldest first).
    TodayKWh: float option
    LastWashKWh: float option
    Hourly: float[]
}

[<Import("fetchWasher", "./WasherCanvas.js")>]
let private fetchJs(url: string) : JS.Promise<obj> = jsNative

let private text (o: obj) (name: string) : string option =
    match o?(name): obj with
    | :? string as s when s.Trim() <> "" -> Some s
    | _ -> None

let private flag (o: obj) (name: string) =
    match o?(name): obj with
    | :? bool as b -> b
    | _ -> false

let private int' (o: obj) (name: string) : int option =
    match o?(name): obj with
    | :? float as f -> Some(int f)
    | _ -> None

let private float' (o: obj) (name: string) : float option =
    match o?(name): obj with
    | :? float as f -> Some f
    | _ -> None

/// A nested object, or null.
let private child (o: obj) (name: string) : obj =
    match o?(name): obj with
    | null -> null
    | c -> c

let private parse(o: obj) : Status =
    let state = text o "state" |> Option.defaultValue ""

    {
        Name = text o "name" |> Option.defaultValue "Washer"
        Connected = flag o "connected"
        State = state
        Running = flag o "running"
        Done = flag o "done"
        Paused = state.ToLower() = "pause"
        Stage = text o "stage"
        Stages =
            match o?stages: obj with
            | :? (obj[]) as a ->
                a
                |> Array.choose(fun s ->
                    match s with
                    | :? string as s -> Some s
                    | _ -> None)
            | _ -> [||]
        ProgressPct = int' o "progressPct"
        RemainingMin = int' o "remainingMin"
        Course = text o "course"
        Power = text o "power"
        RemoteControl = flag o "remoteControl"
        DrainRunning = flag o "drainRunning"
        AllowWrites = flag o "allowWrites"
        DrainService =
            match o?services: obj with
            | null -> None
            | services -> text services "drain"
        RunningService =
            match o?services: obj with
            | null -> None
            | services -> text services "running"
        WashesUntilClean =
            match child o "care" with
            | null -> None
            | care -> int' care "washesUntil"
        MonthKWh =
            match child o "energy" with
            | null -> None
            | e -> float' e "thisMonthKWh"
        MonthCost =
            match child o "energy" with
            | null -> None
            | e -> float' e "cost"
        Currency =
            match child o "energy" with
            | null -> ""
            | e -> text e "currency" |> Option.defaultValue ""
        Last7Days =
            match child o "usage" with
            | null -> None
            | u -> int' u "last7Days"
        MostUsed =
            match child o "usage" with
            | null -> None
            | u -> text u "mostUsed"
        WashesSince =
            match child o "care" with
            | null -> None
            | c -> int' c "washesSince"
        CleanEvery =
            match child o "care" with
            | null -> None
            | c -> int' c "every"
        LastClean =
            match child o "care" with
            | null -> None
            | c -> text c "lastClean"
        MonthSince =
            match child o "energy" with
            | null -> None
            | e -> float' e "monthSince"
        LifetimeKWh =
            match child o "energy" with
            | null -> None
            | e -> float' e "lifetimeKWh"
        WaterLitres = float' o "waterLitres"
        Watts =
            match child o "energy" with
            | null -> None
            | e -> float' e "watts"
        TodayKWh =
            match child o "energy" with
            | null -> None
            | e -> float' e "todayKWh"
        LastWashKWh =
            match child o "energy" with
            | null -> None
            | e -> float' e "lastWashKWh"
        Hourly =
            match child o "energy" with
            | null -> [||]
            | e ->
                match e?hourly: obj with
                | :? (obj[]) as a -> a |> Array.map(fun h -> float' h "wh" |> Option.defaultValue 0.0)
                | _ -> [||]
    }

/// The drum clean line and whether it needs attention: "Drum clean due", "after 1 wash".
let careLine(s: Status) =
    match s.WashesUntilClean with
    | Some 0 -> "Drum clean due", true
    | Some 1 -> "Drum clean after 1 wash", true
    | Some n -> $"Drum clean in {n} washes", false
    | None -> "", false

/// Energy this month (with its cost) and the washes of the last 7 days.
let statsLines(s: Status) = [|
    match s.MonthKWh with
    | Some kwh ->
        let cost =
            match s.MonthCost with
            | Some c when c > 0.0 -> " · " + s.Currency + c.ToString("0.0")
            | _ -> ""

        "This month " + kwh.ToString("0.00") + " kWh" + cost
    | None -> ()
    match s.Last7Days with
    | Some n ->
        let most =
            match s.MostUsed with
            | Some m -> " · mostly " + m
            | None -> ""

        let washes = if n = 1 then "wash" else "washes"
        $"{n} {washes} in 7 days{most}"
    | None -> ()
|]

/// The status URL: the action's own, else the Homebridge host on port 8582.
let statusUrl (homebridgeHost: string) (own: string option) =
    match own |> Option.map(fun u -> u.Trim()) with
    | Some u when u <> "" -> if u.Contains "://" then u else "http://" + u
    | _ ->
        let host = (homebridgeHost |> Option.ofObj |> Option.defaultValue "").Trim()

        if host = "" then
            ""
        else
            let withScheme = if host.Contains "://" then host else "http://" + host

            try
                let uri = System.Uri withScheme
                $"{uri.Scheme}://{uri.Host}:8582/status"
            with _ ->
                ""

let fetch(url: string) : Async<Result<Status, string>> =
    async {
        let! result = fetchJs url |> Async.AwaitPromise

        match result?error: obj with
        | :? string as e when e <> "" -> return Error e
        | _ -> return Ok(parse result)
    }

/// Within this many minutes of the end, the washer moves to a dial strip.
let endingMinutes = 10

/// What the washer is doing, for the drawing and the Smart Panel.
/// running, ending (last minutes), paused, drain, done, idle, off.
let phase(s: Status) =
    if s.DrainRunning then
        "drain"
    elif s.Paused then
        "paused"
    elif s.Running then
        match s.RemainingMin with
        | Some m when m <= endingMinutes -> "ending"
        | _ -> "running"
    elif s.Done then
        "done"
    elif (s.Power |> Option.defaultValue "").ToLower() = "off" then
        "off"
    else
        "idle"

/// What the controls can do to the washer.
[<RequireQualifiedAccess>]
type Command =
    | Pause
    | Resume
    /// Starts the course selected on the washer.
    | Start
    | Drain

/// The command the washer's phase allows now.
let command(s: Status) =
    match phase s with
    | "running"
    | "ending"
    | "drain" -> Some Command.Pause
    | "paused" -> Some Command.Resume
    | "idle" -> Some Command.Start
    | "done" -> Some Command.Drain
    | _ -> None

/// The washer shows that the command worked.
let achieved (command: Command) (s: Status) =
    match command, phase s with
    | Command.Pause, "paused"
    | Command.Drain, "drain" -> true
    | (Command.Resume | Command.Start), ("running" | "ending" | "drain") -> true
    | _ -> false

let commandText (command: Command) (s: Status) =
    match command with
    | Command.Pause -> "pause"
    | Command.Resume -> "resume"
    | Command.Start -> "start " + (s.Course |> Option.defaultValue "the cycle")
    | Command.Drain -> "Drain/Spin"

/// The drawing: plain values only (passed to WasherCanvas.js as they are).
type Model = {
    Title: string
    Phase: string
    Course: string
    Stage: string
    Stages: string[]
    RemainingMin: int
    Pct: int
    /// The bottom line of a dial strip ("" for none) and its tone: accent, warn or grey.
    Hint: string
    HintTone: string
    /// An error instead of the washer (offline, not set up).
    Error: string
    /// Drum clean line ("" for none) and whether it needs attention.
    Care: string
    CareWarn: bool
    /// Energy and usage lines, shown while no cycle runs.
    Stats: string[]
    /// The page shown: 0 the cycle, 1 maintenance, 2 energy (a tap steps through them).
    Page: int
    /// Maintenance and energy values (-1 or "" when the washer plugin doesn't send them).
    WashesSince: int
    CleanEvery: int
    WashesUntil: int
    LastClean: string
    MonthKWh: float
    MonthCost: float
    Currency: string
    MonthSince: float
    LifetimeKWh: float
    WaterLitres: float
    Watts: float
    TodayKWh: float
    LastWashKWh: float
    Hourly: float[]
}

/// Pages a tap steps through.
let pageCount = 3

let model (title: string) (fetched: Result<Status, string> option) (hint: string) (hintTone: string) (page: int) =
    let blank = {
        Title = title
        Phase = ""
        Course = ""
        Stage = ""
        Stages = [||]
        RemainingMin = -1
        Pct = -1
        Hint = ""
        HintTone = ""
        Error = ""
        Care = ""
        CareWarn = false
        Stats = [||]
        Page = page
        WashesSince = -1
        CleanEvery = -1
        WashesUntil = -1
        LastClean = ""
        MonthKWh = -1.0
        MonthCost = -1.0
        Currency = ""
        MonthSince = -1.0
        LifetimeKWh = -1.0
        WaterLitres = -1.0
        Watts = -1.0
        TodayKWh = -1.0
        LastWashKWh = -1.0
        Hourly = [||]
    }

    match fetched with
    | None -> { blank with Error = "Connecting…" }
    | Some(Error e) -> { blank with Error = e }
    | Some(Ok s) when not s.Connected -> { blank with Error = "Washer offline" }
    | Some(Ok s) -> {
        blank with
            Title = if title = "" then s.Name else title
            Phase = phase s
            Course = s.Course |> Option.defaultValue ""
            Stage = s.Stage |> Option.defaultValue ""
            Stages = s.Stages
            RemainingMin = s.RemainingMin |> Option.defaultValue -1
            Pct = s.ProgressPct |> Option.defaultValue -1
            Hint = hint
            HintTone = hintTone
            Care = fst(careLine s)
            CareWarn = snd(careLine s)
            Stats = statsLines s
            WashesSince = s.WashesSince |> Option.defaultValue -1
            CleanEvery = s.CleanEvery |> Option.defaultValue -1
            WashesUntil = s.WashesUntilClean |> Option.defaultValue -1
            LastClean = s.LastClean |> Option.defaultValue ""
            MonthKWh = s.MonthKWh |> Option.defaultValue -1.0
            MonthCost = s.MonthCost |> Option.defaultValue -1.0
            Currency = s.Currency
            MonthSince = s.MonthSince |> Option.defaultValue -1.0
            LifetimeKWh = s.LifetimeKWh |> Option.defaultValue -1.0
            WaterLitres = s.WaterLitres |> Option.defaultValue -1.0
            Watts = s.Watts |> Option.defaultValue -1.0
            TodayKWh = s.TodayKWh |> Option.defaultValue -1.0
            LastWashKWh = s.LastWashKWh |> Option.defaultValue -1.0
            Hourly = s.Hourly
      }

[<Import("signature", "./WasherCanvas.js")>]
let signature(model: Model) : string = jsNative

[<Import("renderDial", "./WasherCanvas.js")>]
let renderDial(model: Model) : string = jsNative

[<Import("renderKey", "./WasherCanvas.js")>]
let renderKey(model: Model) : string = jsNative
