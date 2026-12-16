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
    // GLX, Qt's default on X11. EGL (xcb_egl) would let mpv map VA-API frames into GL with no
    // copy, but on lilfucker (Qt 6.10, Mesa, Renoir) Qt WebEngine's GPU side and Qt Quick then
    // fight over EGL and the window never gets a context (eglMakeCurrent: EGL_BAD_ACCESS). Until
    // that's solved mpv decodes with VA-API and copies frames back (vaapi-copy). Set
    // QT_XCB_GL_INTEGRATION=xcb_egl to try it again.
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
