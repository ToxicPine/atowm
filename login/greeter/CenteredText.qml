import QtQuick

// Center the ink, including the short chevron and all-caps Orbitron labels.
// A stable sample keeps clocks and animated text from bobbing between frames.
Text {
    id: label
    property string sample: text
    property int opticalOffset: 0
    textFormat: Text.PlainText
    anchors.verticalCenter: parent.verticalCenter
    anchors.verticalCenterOffset: opticalOffset + Math.round(height / 2 - baselineOffset -
        metrics.tightBoundingRect.y - metrics.tightBoundingRect.height / 2)
    TextMetrics {
        id: metrics
        text: label.sample
        font: label.font
    }
}
