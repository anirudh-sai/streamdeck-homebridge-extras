module StreamDeck.Homebridge.PiActionReadout

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge
open StreamDeck.Homebridge.PiModel

let view (model: PiModel) (dispatch: PiMsg -> unit) = [
    let characteristicSelector = PiCharacteristicSelector.view model dispatch

    yield! PiAccessorySelector.view model dispatch model.ReadoutAccessories

    match model.ActionSetting.AccessoryId with
    | Some uniqueId when model.ReadoutAccessories.ContainsKey uniqueId ->
        let accessory = model.ReadoutAccessories |> Map.find uniqueId
        characteristicSelector accessory

        Pi.input "Label" [
            prop.placeholder accessory.serviceName
            prop.value(model.ActionSetting.Label |> Option.defaultValue "")
            prop.onChange(fun (value: string) ->
                let label = if value.Trim() = "" then None else Some value
                dispatch <| PiMsg.ChangeLabel label)
        ]

        match model.ActionSetting.CharacteristicType with
        | Some characteristicType ->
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

                Pi.row "Now" [
                    Html.div [
                        prop.className SdPi.ItemValue
                        prop.style [ style.color(Readout.levelColor reading.Level) ]
                        prop.text text
                    ]
                ]
            | None -> ()

            PiConfirmation.view
        | None -> ()
    | _ -> ()
]
