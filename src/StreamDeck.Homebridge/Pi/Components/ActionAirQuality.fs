module StreamDeck.Homebridge.PiActionAirQuality

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge
open StreamDeck.Homebridge.PiModel

/// Sensors that report an air quality rating. The dial reads PM2.5 and PM10 from the same one.
let private airQualitySensors(model: PiModel) =
    model.ReadoutAccessories
    |> Map.filter(fun _ accessory ->
        accessory.serviceCharacteristics
        |> Array.exists(fun ch -> ch.``type`` = "AirQuality"))

let private nowRow (label: string) (accessory: Client.AccessoryDetails) (characteristicType: string) =
    match
        accessory.serviceCharacteristics
        |> Array.tryFind(fun x -> x.``type`` = characteristicType)
    with
    | Some ch ->
        let reading = Readout.describe ch

        let text =
            if reading.Unit = "" then
                reading.Text
            else
                $"{reading.Text} {reading.Unit}"

        Pi.row label [
            Html.div [
                prop.className SdPi.ItemValue
                prop.style [ style.color(Readout.levelColor reading.Level) ]
                prop.text text
            ]
        ]
    | None -> Pi.row label [ Html.div [ prop.className SdPi.ItemValue; prop.text "not reported" ] ]

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    let sensors = airQualitySensors model

    yield! PiAccessorySelector.view model dispatch sensors

    match model.ActionSetting.AccessoryId with
    | Some uniqueId when sensors.ContainsKey uniqueId ->
        let accessory = sensors |> Map.find uniqueId

        Pi.input "Label" [
            prop.placeholder accessory.serviceName
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let label = if value.Trim() = "" then None else Some value
                dispatch <| PiMsg.ChangeLabel label)
        ]

        nowRow "Air quality" accessory "AirQuality"
        nowRow "PM2.5" accessory "PM2_5Density"
        nowRow "PM10" accessory "PM10Density"
    | _ -> ()
]
