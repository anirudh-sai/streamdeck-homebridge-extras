module StreamDeck.Homebridge.PiView

open Feliz
open StreamDeck.SDK.Css
open StreamDeck.SDK.Components
open StreamDeck.Homebridge
open StreamDeck.Homebridge.PiModel

let render (model: PiModel) (dispatch: PiMsg -> unit) =
    Feliz.Html.div [
        prop.className SdPi.Wrapper
        prop.children [
            match model.IsLoading with
            | Ok true -> Pi.message "info" "orange" "Waiting for Homebridge API response ..."
            | _ ->
                match model.IsLoading with
                | Error error -> Pi.message "caution" "red" error
                | _ -> ()

                match model.Client with
                | Error error -> yield! PiLogin.view model dispatch error
                | Ok _ ->
                    match model.ActionType with
                    | None ->
                        Pi.select "Action Type" [
                            prop.value(model.ActionType |> Option.defaultValue "DEFAULT")
                            prop.children [
                                Html.option [ prop.value "DEFAULT" ]
                                Html.option [ prop.value Domain.ActionName.ConfigUi; prop.text "Config UI" ]
                                Html.option [ prop.value Domain.ActionName.Switch; prop.text "Switch" ]
                                Html.option [ prop.value Domain.ActionName.Set; prop.text "Set State" ]
                                Html.option [ prop.value Domain.ActionName.Adjust; prop.text "Adjust State" ]
                                Html.option [ prop.value Domain.ActionName.Readout; prop.text "Sensor Readout" ]
                                Html.option [ prop.value Domain.ActionName.NowPlaying; prop.text "Now Playing" ]
                                Html.option [ prop.value Domain.ActionName.AirQuality; prop.text "Air Quality" ]
                                Html.option [ prop.value Domain.ActionName.TvInput; prop.text "TV Input" ]
                                Html.option [ prop.value Domain.ActionName.Ac; prop.text "AC" ]
                                Html.option [ prop.value Domain.ActionName.Purifier; prop.text "Air Purifier" ]
                                Html.option [ prop.value Domain.ActionName.Washer; prop.text "Washer" ]
                                Html.option [ prop.value Domain.ActionName.Freshener; prop.text "Freshener" ]
                                Html.option [ prop.value Domain.ActionName.Energy; prop.text "Energy Meter" ]
                                Html.option [ prop.value Domain.ActionName.EnergyTotal; prop.text "Energy Total" ]
                                Html.option [ prop.value Domain.ActionName.Sensors; prop.text "Sensors" ]
                                Html.option [ prop.value Domain.ActionName.TvStatus; prop.text "TV Status" ]
                                Html.option [ prop.value Domain.ActionName.SceneStatus; prop.text "Scene Status" ]
                                Html.option [
                                    prop.value Domain.ActionName.SceneController
                                    prop.text "Scene Controller"
                                ]
                                Html.option [ prop.value Domain.ActionName.SmartPanel; prop.text "Smart Panel" ]
                            ]
                            prop.onChange(fun value ->
                                let msg = if value = "DEFAULT" then None else Some value
                                dispatch <| PiMsg.SelectActionType msg)
                        ]
                    | Some Domain.ActionName.ConfigUi -> PiConfirmation.view
                    | Some Domain.ActionName.Switch -> yield! PiActionSwitch.view model dispatch
                    | Some Domain.ActionName.Set -> yield! PiActionSet.view model dispatch
                    | Some Domain.ActionName.Adjust -> yield! PiActionAdjust.view model dispatch
                    | Some Domain.ActionName.Readout -> yield! PiActionReadout.view model dispatch
                    | Some Domain.ActionName.NowPlaying -> yield! PiActionNowPlaying.view model dispatch
                    | Some Domain.ActionName.AirQuality -> yield! PiActionAirQuality.view model dispatch
                    | Some Domain.ActionName.TvInput -> yield! PiActionTvInput.view model dispatch
                    | Some Domain.ActionName.Ac -> yield! PiActionAc.view model dispatch
                    | Some Domain.ActionName.Purifier -> yield! PiActionPurifier.view model dispatch
                    | Some Domain.ActionName.Washer -> yield! PiActionWasher.view model dispatch
                    | Some Domain.ActionName.Freshener -> yield! PiActionFreshener.view model dispatch
                    | Some Domain.ActionName.Energy -> yield! PiActionEnergy.view model dispatch
                    | Some Domain.ActionName.EnergyTotal -> yield! PiActionEnergy.totalView model dispatch
                    | Some Domain.ActionName.Sensors -> yield! PiActionSensors.view model dispatch
                    | Some Domain.ActionName.TvStatus -> yield! PiActionTvStatus.view model dispatch
                    | Some Domain.ActionName.SceneStatus -> yield! PiActionSceneStatus.view model dispatch
                    | Some Domain.ActionName.SceneController -> yield! PiActionSceneStatus.controllerView model dispatch
                    | Some Domain.ActionName.SmartPanel -> yield! PiActionSmartPanel.view model dispatch
                    | Some ty -> Html.p [ prop.text $"Unsupported action type {ty}" ]

                    Pi.button "Logout" (fun _ -> dispatch <| PiMsg.Logout)
        ]
    ]
