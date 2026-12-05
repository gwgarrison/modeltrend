import SwiftUI

/// Credits, licences and links. ECMWF open data is CC BY 4.0: the attribution, licence
/// link, disclaimer and a note that the data was modified are all required.
struct AboutView: View {
    private static func info(_ key: String) -> String? {
        (Bundle.main.object(forInfoDictionaryKey: key) as? String).flatMap { $0.isEmpty ? nil : $0 }
    }

    private var version: String {
        let v = Self.info("CFBundleShortVersionString") ?? "?"
        let b = Self.info("CFBundleVersion") ?? "?"
        return "\(v) (\(b))"
    }

    private var year: Int { Calendar(identifier: .gregorian).component(.year, from: .now) }

    var body: some View {
        Form {
            Section {
                Text("ModelTrend shows how weather model forecasts change from run to run. It displays raw computer model output, not an official forecast. For warnings and official forecasts, use the National Weather Service.")
                LabeledContent("Version", value: version)
            }

            Section("GFS and HRRR") {
                Text("Forecast data from NOAA / National Centers for Environmental Prediction (NCEP), via the NOAA Open Data Dissemination program. US government data, in the public domain.")
            }

            Section {
                Text("Copyright © \(String(year)) European Centre for Medium-Range Weather Forecasts (ECMWF).")
                Link("Source: www.ecmwf.int", destination: URL(string: "https://www.ecmwf.int")!)
                Text("This data is published under a Creative Commons Attribution 4.0 International (CC BY 4.0) licence.")
                Link("creativecommons.org/licenses/by/4.0", destination: URL(string: "https://creativecommons.org/licenses/by/4.0/")!)
                Text("ECMWF does not accept any liability whatsoever for any error or omission in the data, their availability, or for any loss or damage arising from their use.")
            } header: {
                Text("ECMWF")
            } footer: {
                Text("Uses ECMWF IFS open data (0.25°). Changes made by ModelTrend: regridded to a common map grid, converted to US units, and precipitation and snow totals computed over time windows.")
            }

            Section {
                Text("How it works: every model run is compared at the same valid time. Snow is estimated from liquid precipitation at a 10:1 ratio.")
                Text("Map data © Apple and its data providers (see the Legal link on the map).")
            } header: {
                Text("Methods")
            }

            if Self.info("SupportURL") != nil || Self.info("PrivacyURL") != nil {
                Section {
                    if let s = Self.info("SupportURL"), let u = URL(string: s) { Link("Support", destination: u) }
                    if let s = Self.info("PrivacyURL"), let u = URL(string: s) { Link("Privacy Policy", destination: u) }
                }
            }
        }
        .navigationTitle("About")
        .navigationBarTitleDisplayMode(.inline)
    }
}
