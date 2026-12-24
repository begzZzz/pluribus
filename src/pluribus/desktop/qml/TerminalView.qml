import QtQuick
import QtWebEngine
import QtWebChannel

// The page of one terminal block (xterm.js). Loaded only when the web engine is
// available (never in headless tests), so the screen does not depend on it.
// The page talks only to its own session through the web channel.
WebEngineView {
    id: web
    property QtObject session: null   // set by the Loader right after creation
    property real viewZoom: 1         // canvas zoom: the page draws its text at the final size
    zoomFactor: viewZoom
    onLoadingChanged: zoomFactor = Qt.binding(function () { return viewZoom })   // a load resets it
    objectName: "terminalWeb"
    backgroundColor: "#120b1f"
    url: session ? canvas.terminalPageUrl : ""
    settings.localContentCanAccessRemoteUrls: false
    settings.localContentCanAccessFileUrls: true
    settings.javascriptCanOpenWindows: false
    settings.javascriptCanAccessClipboard: true   // copy a selection with Ctrl+C
    settings.javascriptCanPaste: false            // pasting is the user's Ctrl+V, never the page
    settings.pluginsEnabled: false
    settings.focusOnNavigationEnabled: false
    webChannel: WebChannel { id: channel }
    onSessionChanged: if (session) channel.registerObject("bridge", session)

    // The page never leaves its own file: links and redirects are refused.
    onNavigationRequested: function (request) {
        if (request.url.toString() !== canvas.terminalPageUrl.toString()) request.reject()
    }
    onNewWindowRequested: function (request) { }
    onActiveFocusChanged: if (activeFocus) runJavaScript("window.pluribusFocus && window.pluribusFocus()")
}
