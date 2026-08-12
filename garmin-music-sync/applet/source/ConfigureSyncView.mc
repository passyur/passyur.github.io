using Toybox.Application;
using Toybox.Communications;
using Toybox.Graphics;
using Toybox.WatchUi;

// Fetches the catalog from your server and lets the user tick which tracks to
// download. Selections land in Properties.SYNC_LIST, which SyncDelegate drains
// on the next sync.
class ConfigureSyncView extends WatchUi.View {

    private var mStatus;

    function initialize() {
        View.initialize();
        mStatus = "Loading...";
    }

    function onShow() {
        Communications.makeWebRequest(
            Constants.PROVIDER_URL + Constants.CATALOG_PATH,
            null,
            {
                :method       => Communications.HTTP_REQUEST_METHOD_GET,
                :responseType => Communications.HTTP_RESPONSE_CONTENT_TYPE_JSON
            },
            method(:onCatalog)
        );
    }

    function onCatalog(responseCode, data) {
        if (responseCode != 200 || data == null) {
            // 0 here almost always means the cert was rejected or Wi-Fi is not
            // up - not that the server is down. See the README on HTTPS.
            mStatus = "Catalog failed (" + responseCode + ")";
            WatchUi.requestUpdate();
            return;
        }

        Application.getApp().setProperty(Properties.CATALOG, data["tracks"]);
        mStatus = data["tracks"].size() + " tracks available";
        WatchUi.requestUpdate();

        // TODO: push a CheckboxMenu built from data["tracks"], writing the
        // ticked entries into Properties.SYNC_LIST keyed by track id.
    }

    function onUpdate(dc) {
        dc.clear();
        dc.drawText(dc.getWidth() / 2, dc.getHeight() / 2,
                    Graphics.FONT_SMALL, mStatus,
                    Graphics.TEXT_JUSTIFY_CENTER | Graphics.TEXT_JUSTIFY_VCENTER);
    }
}

// Selecting which already-downloaded tracks to queue for playback.
class ConfigurePlaybackView extends WatchUi.View {

    function initialize() {
        View.initialize();
    }

    function onUpdate(dc) {
        dc.clear();
        // TODO: list Properties.TRACKS and let the user build a playback queue.
    }
}
