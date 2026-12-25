cask "airclip" do
  version "1.1.9"
  sha256 :no_check

  url "https://github.com/6k1ttles/AirClip/releases/download/v#{version}/AirClip.dmg"
  name "AirClip"
  desc "Zero-cloud, instant Universal Clipboard between macOS and Windows"
  homepage "https://github.com/6k1ttles/AirClip"

  depends_on macos: ">= :monterey"

  app "AirClip.app"

  zap trash: [
    "~/Library/Application Support/AirClip",
    "~/Library/LaunchAgents/local.airclip.desktop.plist",
  ]
end
