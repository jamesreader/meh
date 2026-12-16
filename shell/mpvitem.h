#pragma once

#include <QQuickFramebufferObject>
#include <QtQml/qqmlregistration.h>

#include <mpv/client.h>
#include <mpv/render_gl.h>

// The video, as a Qt Quick item. One mpv core for the shell's whole life: mehd loads files into
// it over the IPC socket, exactly as it did with a separate mpv process.
class MpvItem : public QQuickFramebufferObject
{
    Q_OBJECT
    QML_ELEMENT

public:
    explicit MpvItem(QQuickItem *parent = nullptr);
    ~MpvItem() override;
    Renderer *createRenderer() const override;

    mpv_handle *mpv = nullptr;
    mpv_render_context *render = nullptr;  // created and freed on the render thread

private:
    void drainEvents();
};
