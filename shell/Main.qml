import QtQuick
import QtQuick.Window
import QtWebEngine
import Meh

// The video at the bottom, the MEH. UI over it. The page is transparent wherever it draws
// nothing, so while a movie plays the player controls float over the picture.
Window {
    id: win
    required property url startUrl
    required property bool showWeb

    title: "MEH."  // the Plex/MEH. switch finds this window by its title too
    visibility: Window.FullScreen
    visible: true
    color: "black"

    MpvItem {
        anchors.fill: parent
    }

    WebEngineView {
        id: web
        anchors.fill: parent
        visible: win.showWeb
        url: win.showWeb ? win.startUrl : "about:blank"
        backgroundColor: "transparent"
        focus: true
        settings.playbackRequiresUserGesture: false
        settings.showScrollBars: false

        Component.onCompleted: forceActiveFocus()
        onContextMenuRequested: (request) => request.accepted = true
        // mehd restarting (a deploy) or the page crashing: try again rather than sit on an error.
        onLoadingChanged: (info) => {
            if (info.status === WebEngineLoadingInfo.LoadFailedStatus) retry.start()
        }
        onRenderProcessTerminated: retry.start()
    }

    Timer {
        id: retry
        interval: 2000
        onTriggered: web.reload()
    }
}
