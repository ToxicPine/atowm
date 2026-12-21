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
    readonly property int litRibs: Math.ceil(progress * Theme.notice.gauge_steps)
    property real typed: 1

    function showError(subject: string, message: string, origin = "SIGN IN"): void {
        source = origin.replace(/\s+/g, " ").trim()
        title = subject.replace(/\s+/g, " ").trim()
        detail = message.replace(/\s+/g, " ").trim()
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
    BorderImage {
        source: "notice.png"
        border { left: 24; right: 56 }
        width: Math.min(Theme.notice.width, parent.width - 2 * Theme.notice.right)
        height: Theme.notice.height
        anchors.right: parent.right
        anchors.rightMargin: Theme.notice.right - Math.round((1 - notice.opacity) * Theme.notice.slide)
        y: notice.parent.height < 620 ? Theme.notice.gap : Theme.notice.top
        Accessible.role: Accessible.AlertMessage
        Accessible.name: notice.title + ". " + notice.detail
        Rectangle {
            anchors.fill: parent
            color: "transparent"
            border.color: Theme.colors.borderHover
            visible: hover.hovered
        }
        Column {
            x: 32; y: 9
            width: parent.width - x - 14
            spacing: 3
            Item {
                width: parent.width
                height: 18
                CenteredText {
                    id: origin
                    width: Math.max(0, Math.min(7 * text.length, clock.x - 18))
                    maximumLineCount: 1
                    elide: Text.ElideRight
                    text: notice.source
                    color: Theme.colors.warning
                    font { family: "JetBrains Mono"; pixelSize: 11; bold: true }
                }
                Image {
                    readonly property real available: clock.x - origin.width
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(0, Math.floor((available - 18) / 7)) * 7
                    x: origin.width + Math.floor((available - width) / 2)
                    source: "notice-leader.png"
                    horizontalAlignment: Image.AlignLeft
                    fillMode: Image.TileHorizontally
                }
                CenteredText {
                    id: clock
                    width: 35
                    anchors.right: parent.right
                    text: notice.stamp
                    sample: "00:00"
                    color: Theme.colors.textSecondary
                    font { family: "JetBrains Mono"; pixelSize: 11 }
                }
            }
            Item {
                width: parent.width
                height: 20
                CenteredText {
                    opticalOffset: 2
                    readonly property int count: notice.typed >= .78 ? notice.title.length :
                        Math.round(Math.min(Theme.notice.typing_limit, notice.title.length) *
                            Math.max(0, (notice.typed - .1) / .68))
                    width: parent.width
                    sample: notice.title
                    maximumLineCount: 1
                    elide: Text.ElideRight
                    text: count < notice.title.length ? notice.title.slice(0, count) + "▏" : notice.title
                    color: Theme.colors.textStrong
                    font { family: "DejaVu Sans"; pixelSize: 14; bold: true }
                }
            }
            Item {
                width: parent.width
                height: 16
                CenteredText {
                    width: parent.width
                    maximumLineCount: 1
                    elide: Text.ElideRight
                    text: notice.detail
                    opacity: Math.max(0, (notice.typed - .54) / .46)
                    color: Theme.colors.textSecondary
                    font { family: "DejaVu Sans"; pixelSize: 12 }
                }
            }
        }
        Repeater {
            model: notice.motion ? Theme.notice.gauge_steps : 0
            Rectangle {
                required property int index
                x: 5; y: Theme.notice.height - 10 - index * 4
                width: 6; height: 3
                visible: index < notice.litRibs
                gradient: Gradient {
                    GradientStop { position: 0; color: Theme.colors.signalWarning }
                    GradientStop { position: .65; color: Theme.colors.warning }
                    GradientStop { position: 1; color: Theme.colors.signalWarning }
                }
            }
        }
        HoverHandler { id: hover }
        TapHandler { onTapped: notice.dismiss() }
    }
}
