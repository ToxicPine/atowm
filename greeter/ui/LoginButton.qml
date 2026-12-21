import QtQuick
import QtQuick.Controls.Basic
import "Settings.js" as Config
import "Theme.js" as Theme

Button {
    id: button
    property bool confirming: false
    property bool primary: false
    readonly property bool hasIcon: icon.source.toString() !== ""

    implicitWidth: hasIcon ? height : Math.max(98, label.implicitWidth + 34)
    implicitHeight: 40
    hoverEnabled: true
    Accessible.name: confirming ? text + "?" : text
    Keys.onReturnPressed: click()
    Keys.onEnterPressed: click()

    padding: 0
    contentItem: Item {
        CenteredText {
            id: label
            visible: !button.hasIcon
            anchors.horizontalCenter: parent.horizontalCenter
            text: button.text
            color: button.enabled ? Theme.colors.steelText : Theme.colors.iconMuted
            font { family: "DejaVu Sans"; pixelSize: 13; bold: button.primary }
        }
        Image {
            anchors.centerIn: parent
            source: button.icon.source
            sourceSize: Qt.size(20, 20)
            opacity: button.enabled ? 1 : .55
        }
    }
    ToolTip {
        visible: button.hasIcon && !button.confirming && (button.hovered || button.visualFocus)
        delay: button.visualFocus ? 0 : 450
        text: button.text
        padding: 8
        contentItem: Text {
            text: button.text
            color: Theme.colors.text
            font { family: "DejaVu Sans"; pixelSize: 13 }
        }
        background: Rectangle { color: Theme.colors.surface; border.color: Theme.colors.borderEmphasis }
    }
    background: Rectangle {
        border.color: button.visualFocus ? Theme.colors.focus
            : button.hovered ? (button.primary ? Theme.colors.glassHighlight : Theme.colors.borderHover)
            : button.primary ? Theme.colors.glassLight : Theme.colors.enamelEdge
        gradient: Gradient {
            GradientStop { position: 0; color: button.primary ? Theme.colors.glassEdge
                : button.confirming ? Theme.colors.primaryBright : Theme.colors.surfaceTinted }
            GradientStop { position: .48; color: button.primary ? Theme.colors.glassRaised
                : button.confirming ? Theme.colors.primaryStrong : Theme.colors.surfaceHigh }
            GradientStop { position: .51; color: button.primary ? Theme.colors.glass
                : button.confirming ? Theme.colors.primary : Theme.colors.surfaceRaised }
            GradientStop { position: 1; color: button.primary ? Theme.colors.glassDeep
                : button.confirming ? Theme.colors.primaryShade : Theme.colors.surface }
        }
        opacity: button.down ? .55 : button.enabled ? 1 : .6
        Behavior on opacity {
            enabled: Config.settings.motion
            NumberAnimation { duration: 90; easing.type: Easing.OutQuad }
        }
    }
}
