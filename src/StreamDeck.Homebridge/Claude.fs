/// Claude: what Claude Code is doing on the Mac with the helper (working, waiting for the
/// person, idle) and how much of the plan's 5-hour and weekly limits is used. Claude Code
/// hooks and its status line write the files (tools/claude-status), the Now Playing helper
/// serves them (GET /claude); the drawing is in ClaudeCanvas.js.
module StreamDeck.Homebridge.Claude

open System
open Fable.Core
open Fable.Core.JsInterop

type Session = {
    Project: string
    /// "working", "waiting" (for the person) or "idle".
    State: string
    /// Epoch seconds the state began.
    Since: float
}

type Limit = {
    /// Percent used, and epoch seconds it resets (0: not known).
    Pct: int option
    ResetsAt: float
}

type Usage = {
    FiveHour: Limit
    SevenDay: Limit
    /// Epoch seconds the status line last saw it.
    At: float
}

type Snapshot = {
    Sessions: Session[]
    Usage: Usage option
}

[<Import("fetchClaude", "./ClaudeClient.js")>]
let private fetchJs(helperUrl: string) : JS.Promise<obj> = jsNative

let private number(value: obj) : float option =
    match value with
    | :? float as f when not(Double.IsNaN f) -> Some f
    | _ -> None

/// Reset times may come as seconds or milliseconds.
let private seconds(value: float) =
    if value > 1e12 then value / 1000.0 else value

let private limit(value: obj) : Limit =
    if isNull value then
        { Pct = None; ResetsAt = 0.0 }
    else
        {
            Pct = number value?pct |> Option.map int
            ResetsAt = number value?resetsAt |> Option.map seconds |> Option.defaultValue 0.0
        }

/// What Claude Code is doing, or why that is not known.
let fetch(helperUrl: string) : Async<Result<Snapshot, string>> =
    async {
        let! result = fetchJs helperUrl |> Async.AwaitPromise
        let error: obj = result?error

        match error with
        | :? string as e when e <> "" -> return Error e
        | _ ->
            let sessions: obj[] = result?sessions
            let usage: obj = result?usage

            return
                Ok {
                    Sessions =
                        sessions
                        |> Array.map(fun s -> {
                            Project = s?project
                            State = s?state
                            Since = number s?since |> Option.defaultValue 0.0
                        })
                    Usage =
                        if isNull usage then
                            None
                        else
                            Some {
                                FiveHour = limit usage?fiveHour
                                SevenDay = limit usage?sevenDay
                                At = number usage?at |> Option.defaultValue 0.0
                            }
                }
    }

/// What a Claude key or dial shows (drawn by ClaudeCanvas.js).
type Model = {
    Title: string
    /// 0: the sessions, 1: the plan usage.
    Page: int
    Offline: bool
    Error: string
    Working: int
    Waiting: int
    Idle: int
    /// The session that matters most (waiting, then working, then idle; the longest in it), and
    /// whole minutes it has been in that state.
    Focus: string
    FocusMin: int
    /// Percent used (-1: not known) and whole minutes to the reset (-1: not known).
    FivePct: int
    FiveResetMin: int
    WeekPct: int
    WeekResetMin: int
}

let private rank(state: string) =
    match state with
    | "waiting" -> 0
    | "working" -> 1
    | _ -> 2

let private minutesTo (now: float) (epoch: float) =
    if epoch > 0.0 then
        max 0 (int(ceil((epoch - now) / 60.0)))
    else
        -1

/// A plan limit whose window has ended is back at 0 (the status line has not said so yet).
let private pctNow (now: float) (l: Limit) =
    match l.Pct with
    | Some _ when l.ResetsAt > 0.0 && l.ResetsAt <= now -> 0
    | Some p -> p
    | None -> -1

let model (title: string) (page: int) (snapshot: Result<Snapshot, string> option) (now: float) =
    let empty = {
        Title = title
        Page = page
        Offline = false
        Error = ""
        Working = 0
        Waiting = 0
        Idle = 0
        Focus = ""
        FocusMin = 0
        FivePct = -1
        FiveResetMin = -1
        WeekPct = -1
        WeekResetMin = -1
    }

    match snapshot with
    | None -> {
        empty with
            Offline = true
            Error = "Connecting"
      }
    | Some(Error e) -> { empty with Offline = true; Error = e }
    | Some(Ok s) ->
        let count state =
            s.Sessions |> Array.filter(fun x -> x.State = state) |> Array.length

        let focus =
            s.Sessions
            |> Array.sortBy(fun x -> rank x.State, x.Since)
            |> Array.tryHead

        let usage fiveOrWeek =
            s.Usage |> Option.map fiveOrWeek

        let five = usage(fun u -> u.FiveHour)
        let week = usage(fun u -> u.SevenDay)

        {
            empty with
                Working = count "working"
                Waiting = count "waiting"
                Idle = count "idle"
                Focus = focus |> Option.map(fun x -> x.Project) |> Option.defaultValue ""
                FocusMin =
                    focus
                    |> Option.map(fun x -> max 0 (int((now - x.Since) / 60.0)))
                    |> Option.defaultValue 0
                FivePct = five |> Option.map(pctNow now) |> Option.defaultValue -1
                FiveResetMin =
                    five
                    |> Option.map(fun l -> minutesTo now l.ResetsAt)
                    |> Option.defaultValue -1
                WeekPct = week |> Option.map(pctNow now) |> Option.defaultValue -1
                WeekResetMin =
                    week
                    |> Option.map(fun l -> minutesTo now l.ResetsAt)
                    |> Option.defaultValue -1
        }

[<Import("signature", "./ClaudeCanvas.js")>]
let signature(model: Model) : string = jsNative

[<Import("renderDial", "./ClaudeCanvas.js")>]
let renderDial(model: Model) : string = jsNative

[<Import("renderKey", "./ClaudeCanvas.js")>]
let renderKey(model: Model) : string = jsNative
