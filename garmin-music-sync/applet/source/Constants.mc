// Keys for the object store.
module Properties {
    enum {
        CATALOG,        // last catalog fetched from the server
        SYNC_LIST,      // { trackId => trackInfo } queued for download
        DELETE_LIST,    // [ trackId ] queued for removal
        TRACKS,         // { trackId => trackInfo } currently on the watch
        APP_VERSION
    }
}

// Bumping `current` wipes the object store on next launch. Do this whenever the
// shape of anything above changes, otherwise old installs read garbage.
module Versions {
    enum {
        V1 = 0,
    }

    const current = V1;
}

// Keys within a single track's dictionary entry.
module TrackInfo {
    enum {
        URL,
        ID,
        TITLE,
        ARTIST,
        TYPE            // "mp3" | "m4a" | "wav" | "adts"
    }
}

module Constants {
    // Must be HTTPS with a certificate the device trusts. Real hardware
    // enforces this - only the simulator can be told to skip it. A self-signed
    // cert on a phone-local server will NOT work; see the README.
    const PROVIDER_URL = "https://example.invalid";

    const CATALOG_PATH = "/catalog";
}
