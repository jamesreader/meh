// meh-shell: one full-screen window. libmpv draws the video at the bottom (MpvItem); the MEH. UI
// is a WebEngineView on top with a transparent background, so the player controls float over the
// movie. mehd still drives mpv through its JSON IPC socket, which the embedded mpv serves.
//
// Environment:
//   MEH_UI_URL          the UI to load (default http://127.0.0.1:8765/?shell=1)
//   MEH_SHELL_SOCKET    mpv's IPC socket for mehd (default $XDG_RUNTIME_DIR/meh-shell-mpv.sock)
//   MEH_SHELL_NO_WEB    set: video only, no UI (to tell the two layers apart when debugging)
#include <QGuiApplication>
#include <QQmlApplicationEngine>
#include <QQuickWindow>
#include <QSGRendererInterface>
#include <QUrl>
#include <QtWebEngineQuick/qtwebenginequickglobal.h>
#include <clocale>

int main(int argc, char *argv[])
{
    // EGL, so mpv maps VA-API frames straight into GL (zero-copy hwdec=vaapi). On lilfucker that's
    // 12% of a core for 4K HEVC against 60% with frames copied back through RAM under GLX.
    if (qEnvironmentVariableIsEmpty("QT_XCB_GL_INTEGRATION"))
        qputenv("QT_XCB_GL_INTEGRATION", "xcb_egl");
    // ...and Chromium's ANGLE on EGL too. Left on GLX (its X11 default) its GPU thread holds a GLX
    // context while Qt WebEngine shares buffers through EGL on that same thread, which libglvnd
    // refuses (eglMakeCurrent: EGL_BAD_ACCESS) and WebEngine then aborts ("Failed to query DRM FD
    // for EGL").
    if (qgetenv("QT_XCB_GL_INTEGRATION") == "xcb_egl") {
        QByteArray flags = qgetenv("QTWEBENGINE_CHROMIUM_FLAGS");
        if (!flags.contains("--use-angle="))
            qputenv("QTWEBENGINE_CHROMIUM_FLAGS", (flags + " --use-angle=gl-egl").trimmed());
    }
    // mpv renders through OpenGL; the scene graph must be OpenGL too.
    QQuickWindow::setGraphicsApi(QSGRendererInterface::OpenGL);
    QtWebEngineQuick::initialize();

    QGuiApplication app(argc, argv);
    QGuiApplication::setApplicationName("meh-ui");  // WM_CLASS, which the Plex/MEH. switch looks for
    std::setlocale(LC_NUMERIC, "C");                // libmpv refuses to start otherwise

    const QString url = qEnvironmentVariable("MEH_UI_URL", "http://127.0.0.1:8765/?shell=1");
    QQmlApplicationEngine engine;
    engine.setInitialProperties({{"startUrl", QUrl(url)}, {"showWeb", !qEnvironmentVariableIsSet("MEH_SHELL_NO_WEB")}});
    QObject::connect(&engine, &QQmlApplicationEngine::objectCreationFailed, &app,
                     [] { QCoreApplication::exit(1); }, Qt::QueuedConnection);
    engine.loadFromModule("Meh", "Main");
    return app.exec();
}
