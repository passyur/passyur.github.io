using Toybox.Application;
using Toybox.Communications;
using Toybox.Media;

// The part that matters: pulls selected tracks from your own server over Wi-Fi.
//
// Sync only ever runs over Wi-Fi - Garmin does not route provider sync over the
// Bluetooth link to the phone. If the watch cannot reach the server on Wi-Fi,
// nothing here fires.
class SyncDelegate extends Media.SyncDelegate {

    private var mSyncList;
    private var mDeleteList;
    private var mTotalToSync;
    private var mSynced;

    function initialize() {
        SyncDelegate.initialize();

        var app = Application.getApp();

        mSyncList = app.getProperty(Properties.SYNC_LIST);
        if (mSyncList == null) {
            mSyncList = {};
        }

        mDeleteList = app.getProperty(Properties.DELETE_LIST);
        if (mDeleteList == null) {
            mDeleteList = [];
        }

        mSynced = 0;
    }

    // The system asks this before bothering to bring up Wi-Fi.
    function isSyncNeeded() {
        return (mSyncList.size() != 0) || (mDeleteList.size() != 0);
    }

    function onStartSync() {
        mTotalToSync = mSyncList.size() + mDeleteList.size();

        deleteTracks();
        syncNextTrack();
    }

    // The user can cancel mid-sync from the watch.
    function onStopSync() {
        Media.notifySyncComplete(null);
    }

    private function deleteTracks() {
        var app = Application.getApp();
        var tracks = app.getProperty(Properties.TRACKS);

        if (tracks == null) {
            return;
        }

        for (var i = 0; i < mDeleteList.size(); ++i) {
            var id = mDeleteList[i];

            Media.deleteCachedItem(new Media.ContentRef(id, Media.CONTENT_TYPE_AUDIO));
            tracks.remove(id);

            onItemSynced();
        }

        app.setProperty(Properties.TRACKS, tracks);
        app.deleteProperty(Properties.DELETE_LIST);
    }

    private function syncNextTrack() {
        var ids = mSyncList.keys();

        if (ids.size() == 0) {
            Media.notifySyncComplete(null);
            return;
        }

        var id = ids[0];
        var track = mSyncList[id];

        if (track == null) {
            mSyncList.remove(id);
            syncNextTrack();
            return;
        }

        // responseType AUDIO plus a mediaEncoding is what tells the system to
        // stream this straight into the encrypted media sandbox rather than
        // handing us bytes we have nowhere to put.
        var options = {
            :method        => Communications.HTTP_REQUEST_METHOD_GET,
            :responseType  => Communications.HTTP_RESPONSE_CONTENT_TYPE_AUDIO,
            :mediaEncoding => encodingFor(track[TrackInfo.TYPE])
        };

        Communications.makeWebRequest(
            track[TrackInfo.URL],
            null,
            options,
            method(:onTrackDownloaded)
        );
    }

    function onTrackDownloaded(responseCode, data) {
        var ids = mSyncList.keys();
        if (ids.size() == 0) {
            Media.notifySyncComplete(null);
            return;
        }

        var id = ids[0];
        var track = mSyncList[id];

        if (responseCode == 200 && data != null) {
            var app = Application.getApp();

            var tracks = app.getProperty(Properties.TRACKS);
            if (tracks == null) {
                tracks = {};
            }

            // `data` is a ContentRef pointing at what the system just wrote.
            // Record the refId so ContentDelegate can find it again later.
            track[TrackInfo.ID] = data.getId();
            tracks[id] = track;

            app.setProperty(Properties.TRACKS, tracks);
        } else {
            // Surface the failure rather than silently dropping the track.
            Media.notifySyncComplete(Media.SYNC_ERROR_GENERIC);
            return;
        }

        mSyncList.remove(id);
        Application.getApp().setProperty(Properties.SYNC_LIST, mSyncList);

        onItemSynced();
        syncNextTrack();
    }

    private function onItemSynced() {
        mSynced += 1;
        Media.notifySyncProgress((mSynced * 100) / mTotalToSync);
    }

    private function encodingFor(type) {
        if (type == null) {
            return Media.ENCODING_INVALID;
        } else if (type.equals("mp3")) {
            return Media.ENCODING_MP3;
        } else if (type.equals("m4a")) {
            return Media.ENCODING_M4A;
        } else if (type.equals("wav")) {
            return Media.ENCODING_WAV;
        } else if (type.equals("adts")) {
            return Media.ENCODING_ADTS;
        }

        return Media.ENCODING_INVALID;
    }
}
