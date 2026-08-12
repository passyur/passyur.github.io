using Toybox.Application;
using Toybox.Media;

// Entry point. An audio content provider app is never "opened" by the user in
// the usual sense - the system media player instantiates it and calls into
// whichever of these hooks matches what the user is doing (configuring a sync,
// running a sync, configuring playback, or playing).
class PersonalMusicApp extends Application.AudioContentProviderApp {

    function initialize() {
        var version = getProperty(Properties.APP_VERSION);
        if (version != Versions.current) {
            clearProperties();
            Media.resetContentCache();
            setProperty(Properties.APP_VERSION, Versions.current);
        }

        AudioContentProviderApp.initialize();
    }

    // Lets the media player enumerate and play what we have downloaded.
    function getContentDelegate(args) {
        return new ContentDelegate();
    }

    // Drives the actual download when the user triggers a sync.
    function getSyncDelegate() {
        return new SyncDelegate();
    }

    // Shown when the user picks which downloaded tracks to queue up.
    function getPlaybackConfigurationView() {
        return [new ConfigurePlaybackView()];
    }

    // Shown when the user picks which tracks to download.
    function getSyncConfigurationView() {
        return [new ConfigureSyncView()];
    }

    function getProviderIconInfo() {
        return new Media.ProviderIconInfo(Rez.Drawables.LauncherIcon, 0x4CBB17);
    }
}
