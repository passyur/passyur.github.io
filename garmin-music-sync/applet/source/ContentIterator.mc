using Toybox.Application;
using Toybox.Media;

// Walks the tracks the user selected for playback. The media player pulls from
// this rather than reading the sandbox directly.
class ContentIterator extends Media.ContentIterator {

    private var mTracks;    // [ refId ]
    private var mIndex;
    private var mShuffled;

    function initialize() {
        ContentIterator.initialize();

        mShuffled = false;
        mIndex = 0;
        mTracks = [];

        var tracks = Application.getApp().getProperty(Properties.TRACKS);
        if (tracks != null) {
            var ids = tracks.keys();
            for (var i = 0; i < ids.size(); ++i) {
                var track = tracks[ids[i]];
                if (track != null && track[TrackInfo.ID] != null) {
                    mTracks.add(track[TrackInfo.ID]);
                }
            }
        }
    }

    function get() {
        if (mIndex < 0 || mIndex >= mTracks.size()) {
            return null;
        }
        return new Media.ContentRef(mTracks[mIndex], Media.CONTENT_TYPE_AUDIO);
    }

    function next() {
        if (mIndex + 1 >= mTracks.size()) {
            return null;
        }
        mIndex += 1;
        return get();
    }

    function previous() {
        if (mIndex - 1 < 0) {
            return null;
        }
        mIndex -= 1;
        return get();
    }

    function isPreviousAllowed() {
        return true;
    }

    function isPlaybackControllable() {
        return true;
    }

    function isShuffled() {
        return mShuffled;
    }

    function toggleShuffle() {
        mShuffled = !mShuffled;
        // A real implementation reorders mTracks here and restores the original
        // order when toggled back off.
    }

    function getPlaybackContextId() {
        return "personal-music";
    }
}
