using Toybox.Application;
using Toybox.Media;

// Playback-side plumbing. The native media player owns the UI and transport
// controls; this just hands it an iterator over what we have downloaded and
// receives notifications about what the user did.
class ContentDelegate extends Media.ContentDelegate {

    private var mIterator;

    function initialize() {
        ContentDelegate.initialize();
        resetContentIterator();
    }

    function getContentIterator() {
        return mIterator;
    }

    function resetContentIterator() {
        mIterator = new ContentIterator();
        return mIterator;
    }

    function onSong(refId, songEvent, playbackPosition) {
        // Hook for resume-position tracking or play counts. Nothing to report
        // back to a personal server, so left as a no-op.
    }

    function onShuffle() {
        mIterator.toggleShuffle();
    }
}
