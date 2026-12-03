module StreamDeck.Homebridge.PiActionSmartPanel

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge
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

/// What a Smart Panel can fall back to when nothing needs it.
let private idleChoices = [
    "auto", "Automatic"
    "scene", "Scene Status"
    "purifier", "Air Purifier"
    "sensors", "Sensors"
    "power", "Power Circuit total"
    "inverter", "Inverter Circuit total"
    "ac", "AC"
    "airquality", "Air Quality (dial)"
    "tvstatus", "TV Status"
    "nowplaying", "Now Playing"
    "motion", "Sensors: motion"
    "bedroom", "Bedroom on / off"
    "movie", "Movie Mode"
]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    Pi.select "Slot" [
        prop.value(model.ActionSetting.Slot |> Option.defaultValue 1 |> string)
        prop.children [
            for n in 1..12 do
                Html.option [ prop.value(string n); prop.text(string n) ]
        ]
        prop.onChange(fun (value: string) -> dispatch <| PiMsg.ChangeSlot(Some(int value)))
    ]

    Pi.select "When idle" [
        prop.value(model.ActionSetting.Control |> Option.defaultValue "auto")
        prop.children [
            for value, text in idleChoices do
                Html.option [ prop.value value; prop.text text ]
        ]
        prop.onChange(fun (value: string) ->
            dispatch
            <| PiMsg.ChangeControl(if value = "auto" then None else Some value))
    ]

    hint
        "Give each Smart Panel on the page its own slot (keys and dials share 1 to 12). Slot 1 gets the most important thing: the Inverter Circuit total during a power cut, then Now Playing (while something plays), then TV Status (while the TV is on). With three or more Smart Panels the rest show what just changed: the scene, high PM2.5, motion or a door, for 30 s. Otherwise each shows its When idle choice, or (Automatic) the next free reading, then the scene controls: bedroom, Movie Mode and one button per scene. No two show the same thing."

    hint
        "A Smart Panel works like the action it shows (a tap, press or turn does the same), and stays put for 10 s after you touch it. It uses the setups of your other actions: set up Now Playing, TV Status, Air Purifier, AC, Sensors and the Energy Totals (labelled Inverter Circuit and Power Circuit) once, on any page."
]
