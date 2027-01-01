/// The outage watch's guard against freezes: late reads that say nothing about the plugs.
module StreamDeck.Homebridge.OutageWatch

open System

/// Seconds between two looks (about 1 s apart) that mean this Mac stood still.
let private frozenGap = 3.0

/// When the last freeze ended: now, if the watch itself has not looked for a while (this Mac stood
/// still), or when a plug's answer came back very late (the helper stood still), else as before.
let frozeUntil
    (slowSeconds: float)
    (lookedAt: DateTime option)
    (now: DateTime)
    (answers: (float * DateTime)[])
    (before: DateTime)
    =
    let gap =
        match lookedAt with
        | Some at when (now - at).TotalSeconds >= frozenGap -> now
        | _ -> before

    answers
    |> Array.fold (fun until (took, finished) -> if took >= slowSeconds then max until finished else until) gap
