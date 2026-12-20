import QtQuick
import QtQuick.Controls.Basic

Button {
    id: button
    property bool primary: false

    implicitWidth: Math.max(98, label.implicitWidth + 34)
    implicitHeight: 36
    hoverEnabled: true
    Keys.onReturnPressed: click()
    Keys.onEnterPressed: click()

    padding: 0
    contentItem: Item {
        CenteredText {
            id: label
            anchors.horizontalCenter: parent.horizontalCenter
            text: button.text
            color: button.enabled ? "#fff4f2" : "#b4949b"
            font { family: "DejaVu Sans"; pixelSize: 13; bold: button.primary }
        }
    }
    background: Rectangle {
        border.color: button.visualFocus ? "#94f7fc" : button.hovered ? "#ee8898" : "#893444"
        gradient: Gradient {
            GradientStop { position: 0; color: button.primary ? "#ce4357" : "#572431" }
            GradientStop { position: .48; color: button.primary ? "#9c1a33" : "#3a1721" }
            GradientStop { position: .51; color: button.primary ? "#801126" : "#2b101a" }
            GradientStop { position: 1; color: button.primary ? "#620b1c" : "#240d16" }
        }
        opacity: button.down ? .55 : button.enabled ? 1 : .6
        Behavior on opacity { NumberAnimation { duration: 80 } }
    }
}
