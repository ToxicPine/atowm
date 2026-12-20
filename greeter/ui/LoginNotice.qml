import QtQuick
import "Theme.js" as Theme

// Local only. Authentication details never enter the desktop notification bus.
Item {
    id: notice
    required property bool motion
    property string source
    property string title
    property string detail
    property string stamp
    property real progress: 1
    property real typed: 1

    function showError(subject: string, message: string, origin = "SIGN IN"): void {
        source = origin
        title = subject
        detail = message
        stamp = Qt.formatTime(new Date(), "HH:mm")
        expiry.restart()
        if (motion) {
            countdown.restart()
            typing.restart()
        }
    }

    function dismiss(): void {
        expiry.stop()
        countdown.stop()
        typing.stop()
    }

    width: Math.min(parent.width, Theme.notice.shadow_left + Theme.notice.width + Theme.notice.right)
    height: Theme.notice.top + Theme.notice.height + Theme.notice.shadow_bottom
    opacity: expiry.running ? 1 : 0
    visible: opacity > 0
    Behavior on opacity {
        NumberAnimation { duration: notice.motion ? Theme.notice.reveal_ms : 0; easing.type: Easing.OutCubic }
    }
    Timer { id: expiry; interval: 6000 }
    NumberAnimation { id: countdown; target: notice; property: "progress"; from: 1; to: 0; duration: expiry.interval }
    NumberAnimation { id: typing; target: notice; property: "typed"; from: 0; to: 1; duration: Theme.notice.typing_ms }
    Canvas {
        readonly property color scrim: Theme.colors.scrim
        anchors.fill: parent
        onPaint: {
            const ctx = getContext("2d")
            ctx.clearRect(0, 0, width, height)
            ctx.save()
            ctx.scale(width, height)
            const shade = ctx.createRadialGradient(1, 0, 0, 1, 0, 1)
            for (const stop of Theme.vignette) {
                shade.addColorStop(stop[0], Qt.rgba(scrim.r, scrim.g, scrim.b, stop[1]))
            }
            ctx.fillStyle = shade
            ctx.fillRect(0, 0, 1, 1)
            ctx.restore()
        }
    }
    Rectangle {
        width: Math.min(Theme.notice.width, parent.width - 2 * Theme.notice.right)
        height: Theme.notice.height
        anchors.right: parent.right
        anchors.rightMargin: Theme.notice.right - Math.round((1 - notice.opacity) * Theme.notice.slide)
        y: notice.parent.height < 620 ? Theme.notice.gap : Theme.notice.top
        // The frame itself is the countdown track. Leave three solid rows
        // below the face so a fading card never blends two borders together.
        color: hover.hovered ? Theme.colors.borderHover : Theme.colors.borderEmphasis
        Rectangle {
            anchors.fill: parent
            anchors.margins: 1
            anchors.bottomMargin: meter.height
            gradient: Gradient {
                GradientStop { position: 0; color: Theme.colors.surfaceTinted }
                GradientStop { position: .46; color: Theme.colors.surfaceRaised }
                GradientStop { position: 1; color: Theme.colors.surface }
            }
        }
        Accessible.role: Accessible.AlertMessage
        Accessible.name: notice.title + ". " + notice.detail
        Rectangle {
            x: 1; y: 1; width: parent.width - 2; height: 1
            color: hover.hovered ? Theme.colors.primaryHighlight : Theme.colors.primaryBright
        }
        Column {
            x: 14; y: 8
            width: parent.width - 2 * x
            Item {
                width: parent.width
                height: 22
                CenteredText {
                    id: prompt
                    text: "»"
                    color: Theme.colors.warning
                    font { family: "JetBrains Mono"; pixelSize: 16; bold: true }
                }
                CenteredText {
                    anchors.left: prompt.right
                    anchors.leftMargin: 7
                    text: notice.source
                    color: Theme.colors.warning
                    font { family: "JetBrains Mono"; pixelSize: 11; letterSpacing: .7; bold: true }
                }
                CenteredText {
                    anchors.right: parent.right
                    text: notice.stamp
                    sample: "00:00"
                    color: Theme.colors.textMuted
                    font { family: "JetBrains Mono"; pixelSize: 11; letterSpacing: .7 }
                }
            }
            Item {
                width: parent.width
                height: 22
                CenteredText {
                    readonly property int count: Math.round(notice.title.length *
                        Math.min(1, Math.max(0, (notice.typed - .1) / .68)))
                    width: parent.width
                    sample: notice.title
                    elide: Text.ElideRight
                    text: count < notice.title.length ? notice.title.slice(0, count) + "▏" : notice.title
                    color: Theme.colors.textStrong
                    font { family: "DejaVu Sans"; pixelSize: 14; bold: true }
                }
            }
            Item {
                width: parent.width
                height: 22
                CenteredText {
                    width: parent.width
                    elide: Text.ElideRight
                    text: notice.detail
                    opacity: Math.max(0, (notice.typed - .54) / .46)
                    color: Theme.colors.textSecondary
                    font { family: "DejaVu Sans"; pixelSize: 12 }
                }
            }
        }
        Rectangle {
            id: meter
            anchors.bottom: parent.bottom
            visible: notice.motion
            width: Math.round(parent.width * notice.progress)
            height: 3
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: Theme.colors.signalWarning }
                GradientStop { position: 1; color: Theme.colors.warning }
            }
        }
        HoverHandler { id: hover }
        TapHandler { onTapped: notice.dismiss() }
    }
}
