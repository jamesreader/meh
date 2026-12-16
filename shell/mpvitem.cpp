#include "mpvitem.h"

#include <QCoreApplication>
#include <QDir>
#include <QGuiApplication>
#include <QOpenGLContext>
#include <QOpenGLFramebufferObject>
#include <QQuickOpenGLUtils>
#include <QQuickWindow>
#include <QtGui/qguiapplication_platform.h>

namespace {

void *getProcAddress(void *, const char *name)
{
    QOpenGLContext *ctx = QOpenGLContext::currentContext();
    return ctx ? reinterpret_cast<void *>(ctx->getProcAddress(QByteArray(name))) : nullptr;
}

void onUpdate(void *ctx)  // any thread: a new frame is ready
{
    auto *item = static_cast<MpvItem *>(ctx);
    QMetaObject::invokeMethod(item, &QQuickItem::update, Qt::QueuedConnection);
}

QString socketPath()
{
    QString path = qEnvironmentVariable("MEH_SHELL_SOCKET");
    if (path.isEmpty()) {
        const QString dir = qEnvironmentVariable("XDG_RUNTIME_DIR", QDir::tempPath());
        path = dir + "/meh-shell-mpv.sock";
    }
    return path;
}

class MpvRenderer : public QQuickFramebufferObject::Renderer
{
public:
    explicit MpvRenderer(MpvItem *item) : m_item(item) {}

    ~MpvRenderer() override
    {
        if (m_item->render) {
            mpv_render_context_free(m_item->render);
            m_item->render = nullptr;
        }
    }

    QOpenGLFramebufferObject *createFramebufferObject(const QSize &size) override
    {
        if (!m_item->render) {
            mpv_opengl_init_params gl{getProcAddress, nullptr};
            mpv_render_param params[4] = {
                {MPV_RENDER_PARAM_API_TYPE, const_cast<char *>(MPV_RENDER_API_TYPE_OPENGL)},
                {MPV_RENDER_PARAM_OPENGL_INIT_PARAMS, &gl},
                {MPV_RENDER_PARAM_INVALID, nullptr},
                {MPV_RENDER_PARAM_INVALID, nullptr},
            };
            // VA-API needs the X display to share decoded frames with GL.
            if (auto *x11 = qGuiApp->nativeInterface<QNativeInterface::QX11Application>())
                params[2] = {MPV_RENDER_PARAM_X11_DISPLAY, x11->display()};
            if (mpv_render_context_create(&m_item->render, m_item->mpv, params) < 0)
                qFatal("meh-shell: mpv can't render into Qt's OpenGL context");
            mpv_render_context_set_update_callback(m_item->render, onUpdate, m_item);
        }
        return QQuickFramebufferObject::Renderer::createFramebufferObject(size);
    }

    void render() override
    {
        QOpenGLFramebufferObject *fbo = framebufferObject();
        mpv_opengl_fbo target{static_cast<int>(fbo->handle()), fbo->width(), fbo->height(), 0};
        int flip = 0;  // Qt's RHI already shows the FBO the right way up
        // Don't let mpv sleep on Qt's render thread until the frame's display time: the page's
        // frames go through the same thread, and with mpv waiting there the UI stops repainting
        // for as long as a movie plays.
        int block = 0;
        mpv_render_param params[] = {
            {MPV_RENDER_PARAM_OPENGL_FBO, &target},
            {MPV_RENDER_PARAM_FLIP_Y, &flip},
            {MPV_RENDER_PARAM_BLOCK_FOR_TARGET_TIME, &block},
            {MPV_RENDER_PARAM_INVALID, nullptr},
        };
        mpv_render_context_render(m_item->render, params);
        QQuickOpenGLUtils::resetOpenGLState();
    }

private:
    MpvItem *m_item;
};

}  // namespace

MpvItem::MpvItem(QQuickItem *parent) : QQuickFramebufferObject(parent)
{

    mpv = mpv_create();
    if (!mpv)
        qFatal("meh-shell: mpv_create failed");

    // Same choices as mehd's own mpv (backend/mehd/player/mpv.py), minus the window and the keys:
    // the remote talks to the UI now, and the UI tells mehd.
    const QByteArray sock = socketPath().toUtf8();
    const char *options[][2] = {
        {"vo", "libmpv"},
        {"hwdec", "vaapi,vaapi-copy"},  // zero-copy under EGL (main.cpp); copy-back if that fails
        {"idle", "yes"},
        {"keep-open", "no"},
        {"ytdl", "yes"},
        {"osc", "no"},
        {"input-default-bindings", "no"},
        {"input-vo-keyboard", "no"},
        {"slang", "en,eng"},
        {"subs-fallback", "yes"},
        {"sub-visibility", "yes"},
        {"terminal", "yes"},
        {"msg-level", "all=warn"},
        {"input-ipc-server", sock.constData()},
    };
    for (auto &o : options)
        mpv_set_option_string(mpv, o[0], o[1]);
    if (mpv_initialize(mpv) < 0)
        qFatal("meh-shell: mpv_initialize failed");

    mpv_set_wakeup_callback(mpv, [](void *ctx) {
        auto *item = static_cast<MpvItem *>(ctx);
        QMetaObject::invokeMethod(item, [item] { item->drainEvents(); }, Qt::QueuedConnection);
    }, this);
}

MpvItem::~MpvItem()
{
    // The renderer (render thread) frees the render context first; then the core can go.
    if (mpv)
        mpv_terminate_destroy(mpv);
}

QQuickFramebufferObject::Renderer *MpvItem::createRenderer() const
{
    return new MpvRenderer(const_cast<MpvItem *>(this));
}

void MpvItem::drainEvents()
{
    // mehd follows playback over IPC; here we only keep the queue empty and notice a "quit".
    while (mpv) {
        mpv_event *e = mpv_wait_event(mpv, 0);
        if (e->event_id == MPV_EVENT_NONE)
            break;
        if (e->event_id == MPV_EVENT_SHUTDOWN) {
            qWarning("meh-shell: mpv was told to quit; restarting the shell");
            QCoreApplication::exit(1);  // meh-ui.service restarts us (Restart=on-failure)
            return;
        }
    }
}
