module StreamDeck.Homebridge.PiActionNowPlaying

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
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

let private commands = [
    "play_pause", "Play / Pause"
    "skip_backward", "Skip back"
    "skip_forward", "Skip forward"
    "previous", "Previous track"
    "next", "Next track"
    "none", "Nothing"
]

let private displays = [
    "artwork", "Artwork"
    "tl", "Artwork, top-left of 2×2"
    "tr", "Artwork, top-right of 2×2"
    "bl", "Artwork, bottom-left of 2×2"
    "br", "Artwork, bottom-right of 2×2"
    "button", "Button icon"
]

let private optionsOf(items: (string * string) list) = [
    for value, text in items do
        Html.option [ prop.value value; prop.text text ]
]

let private keySettings (model: PiModel) (dispatch: PiMsg -> unit) = [
    let setting = model.ActionSetting
    let command = setting.KeyCommand |> Option.defaultValue "play_pause"
    let display = setting.KeyDisplay |> Option.defaultValue "artwork"

    let change command display seconds =
        let orNone fallback value =
            if value = fallback then None else Some value

        dispatch
        <| PiMsg.ChangeNowPlayingKey(orNone "play_pause" command, orNone "artwork" display, seconds)

    Pi.select "Key press" [
        prop.value command
        prop.children(optionsOf commands)
        prop.onChange(fun (value: string) ->
            // A new press also picks its matching look: a skip key shows its button.
            let display' =
                if value <> "play_pause" && value <> "none" && display = "artwork" then
                    "button"
                else
                    display

            change value display' setting.SkipSeconds)
    ]

    Pi.select "Key shows" [
        prop.value display
        prop.children(optionsOf displays)
        prop.onChange(fun (value: string) -> change command value setting.SkipSeconds)
    ]

    if command = "skip_forward" || command = "skip_backward" then
        Pi.input "Seconds" [
            prop.type' "number"
            prop.min 1
            prop.max 600
            prop.placeholder "10"
            prop.value(setting.SkipSeconds |> Option.map string |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let seconds =
                    match System.Int32.TryParse value with
                    | true, n when n >= 1 && n <= 600 && n <> 10 -> Some n
                    | _ -> None

                change command display seconds)
        ]

    hint
        "For a cover across four keys, add four Now Playing keys in a square and set them to top-left, top-right, bottom-left and bottom-right. Each key can do any press."
]

/// Dial: volume step and what press-and-turn does.
let private dialSettings (model: PiModel) (dispatch: PiMsg -> unit) = [
    let setting = model.ActionSetting

    // Any Homebridge accessory with a rotation speed (a fan), e.g. a HomePod volume.
    let fans =
        model.Accessories
        |> Map.toArray
        |> Array.map snd
        |> Array.filter(fun s ->
            s.serviceCharacteristics
            |> Array.exists(fun c -> c.``type`` = "RotationSpeed"))
        |> Array.sortBy(fun s -> s.serviceName.ToLower())

    Pi.select "Volume from" [
        prop.value(setting.AccessoryId |> Option.defaultValue "")
        prop.children [
            Html.option [ prop.value ""; prop.text "Helper (LG TV)" ]
            for s in fans do
                Html.option [ prop.value s.uniqueId; prop.text s.serviceName ]
        ]
        prop.onChange(fun (value: string) ->
            dispatch
            <| PiMsg.SelectAccessory(if value = "" then None else Some value))
    ]

    // The TV whose eARC and output the volume follows (TV speakers: the TV's own volume).
    match model.TvStatuses with
    | Some(Ok tvs) when tvs.Length > 0 ->
        Pi.select "TV" [
            prop.value(setting.StatusTv |> Option.defaultValue "")
            prop.children [
                Html.option [ prop.value ""; prop.text "First TV" ]
                for tv in tvs do
                    Html.option [ prop.value tv.Id; prop.text tv.Name ]
            ]
            prop.onChange(fun (value: string) ->
                dispatch
                <| PiMsg.SelectStatusTv(if value = "" then None else Some value))
        ]
    | _ -> ()

    let step = setting.VolumeStep |> Option.defaultValue 1
    let skip = setting.PressTurnSkip = Some true

    let change step skip =
        dispatch
        <| PiMsg.ChangeNowPlayingDial((if step = 1 then None else Some step), (if skip then Some true else None))

    Pi.select "Volume step" [
        prop.value(string step)
        prop.children [
            for n in 1..5 do
                Html.option [
                    prop.value(string n)
                    prop.text(if n = 1 then "1 per detent" else $"{n} per detent")
                ]
        ]
        prop.onChange(fun (value: string) ->
            match System.Int32.TryParse value with
            | true, n -> change n skip
            | _ -> ())
    ]

    Html.div [
        prop.className SdPi.Item
        prop.type' "checkbox"
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel; prop.text "Press + turn" ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.children [
                    Html.span [
                        prop.className "sdpi-item-child"
                        prop.children [
                            Html.input [
                                prop.id "np-press-turn-skip"
                                prop.type' "checkbox"
                                prop.isChecked skip
                                prop.onChange(fun (on: bool) -> change step on)
                            ]
                            Html.label [
                                prop.htmlFor "np-press-turn-skip"
                                prop.children [ Html.span []; Html.text "Skips tracks (right: next, left: previous)" ]
                            ]
                        ]
                    ]
                ]
            ]
        ]
    ]

    hint(
        if skip then
            "Dial: turn for volume, press and turn to skip tracks, press (and release without turning) for play/pause, tap for play/pause. The TV volume shows on the strip when an LG TV is on."
        else
            "Dial: turn for volume, press or tap for play/pause. The TV volume shows on the strip when an LG TV is on."
    )
]

/// Helper URL plus its login (the helper's --username / --password). Stored once in the
/// plugin's shared settings, like the Homebridge login: every Now Playing and Energy action
/// uses them. Shared with Energy.
let helperFields (model: PiModel) (dispatch: PiMsg -> unit) = [
    let shared = model.ServerInfo

    let orNone(value: string) =
        if value = "" then None else Some value

    Pi.input "Helper URL" [
        prop.placeholder "http://homebridge-mac.local:8765"
        prop.disabled(not model.GlobalsLoaded)
        prop.value(shared.HelperUrl |> Option.defaultValue "")
        prop.onChange(fun (value: string) -> dispatch <| PiMsg.ChangeHelperUrl(orNone(value.Trim())))
    ]

    Pi.input "Helper user" [
        prop.placeholder "none"
        prop.disabled(not model.GlobalsLoaded)
        prop.value(shared.HelperUser |> Option.defaultValue "")
        prop.onChange(fun (value: string) ->
            dispatch
            <| PiMsg.ChangeHelperLogin(orNone(value.Trim()), shared.HelperPassword))
    ]

    Pi.input "Helper password" [
        prop.type' "password"
        prop.disabled(not model.GlobalsLoaded)
        prop.value(shared.HelperPassword |> Option.defaultValue "")
        prop.onChange(fun (value: string) -> dispatch <| PiMsg.ChangeHelperLogin(shared.HelperUser, orNone value))
    ]

    Html.div [
        prop.className SdPi.Item
        prop.children [
            Html.div [ prop.className SdPi.ItemLabel ]
            Html.div [
                prop.className SdPi.ItemValue
                prop.style [ style.color "#9e9e9e"; style.fontSize 11 ]
                prop.text
                    "Helper settings are shared: set them once and every Now Playing and Energy Meter action uses them."
            ]
        ]
    ]
]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    yield! helperFields model dispatch

    if model.IsEncoder then
        yield! dialSettings model dispatch
    else
        yield! keySettings model dispatch
]

/// "Show": Dynamic (the action's usual paging and switching by itself) or one fixed screen
/// for this button, so several buttons can each show one.
let showSelect (model: PiModel) (dispatch: PiMsg -> unit) (choices: (string * string) list) =
    Pi.select "Show" [
        prop.value(model.ActionSetting.Control |> Option.defaultValue "dynamic")
        prop.children [
            Html.option [ prop.value "dynamic"; prop.text "Dynamic (as now)" ]
            for value, text in choices do
                Html.option [ prop.value value; prop.text text ]
        ]
        prop.onChange(fun (value: string) ->
            dispatch
            <| PiMsg.ChangeControl(if value = "dynamic" then None else Some value))
    ]
