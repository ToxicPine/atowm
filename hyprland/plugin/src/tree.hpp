// The tiles of one workspace, as a tree of splits, tabs and stacks.
//
// This file knows nothing about Hyprland. Windows are numbers, so the rules can be tested alone.
#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <string_view>
#include <vector>

namespace atowm {

// A split cannot make a window smaller than this many pixels.
inline constexpr double SMALLEST = 50;

enum class Layout : uint8_t { Row, Column, Tabs, Stack };
enum class Direction : uint8_t { Left, Right, Up, Down };
enum class Side : uint8_t { Left, Right, Above, Below, Tab };

struct Box {
    double x = 0, y = 0, w = 0, h = 0;

    bool contains(double px, double py) const {
        return px >= x && py >= y && px < x + w && py < y + h;
    }
};

struct Metrics {
    double gap = 0;
    double title = 0;
    double titleGap = 0;    // Between a title and its window.
    double tabGap = 0;      // Between two titles.
    bool singleTitles = false;    // Also give a title to windows outside a tab group.
};

struct Node {
    uint32_t id = 0;
    uint64_t window = 0;    // 0 for a container.
    Layout layout = Layout::Row;
    Layout split = Layout::Row;    // What `layout toggle split` returns to.
    double share = 0;    // Of its split. 0 takes an average share at the next arrangement.
    uint64_t stamp = 0;    // Higher is more recent. Only windows have one.
    Node* parent = nullptr;
    std::vector<std::unique_ptr<Node>> children;

    Box box;    // Everything, with titles.
    Box content;    // Only the window.
    Box title;    // Empty without a title.
    bool visible = false;

    bool leaf() const { return window != 0; }
    size_t index() const;
    uint64_t recent() const;
    Node* active() const;    // The child that had focus last.
    Node* activeLeaf();
    bool contains(const Node* other) const;
};

bool grouped(Layout layout);
std::optional<Direction> direction(std::string_view name);
std::optional<Side> side(std::string_view name);

class Tree {
  public:
    explicit Tree(Layout orientation);

    Node* root() { return m_root.get(); }
    Node* find(uint64_t window);
    // The container that `focus parent` selected, or the window that had focus last.
    Node* target();
    Node* selected() { return m_selected; }
    bool empty() const { return m_root->children.empty(); }

    // A new window stays behind the current tab until it gets focus.
    void insert(uint64_t window);
    void insert(uint64_t window, Node* anchor, Side side);
    // Returns the window that had focus before it, close by.
    uint64_t remove(uint64_t window);
    void replace(uint64_t window, uint64_t other);
    void focus(uint64_t window);

    bool selectParent();
    bool selectChild();
    void wrap(Node* node, Layout layout);
    void arrangeAs(Node* node, Layout layout);
    void toggleSplit(Node* node);

    struct Neighbour {
        Node* window = nullptr;
        Node* wrapped = nullptr;    // The far end, if nothing is closer.
    };
    Neighbour neighbour(Node* from, Direction direction);
    // False at the edge of the workspace.
    bool move(Node* node, Direction direction);
    void swap(Node* a, Node* b);
    void place(Node* node, Side side, Node* anchor);

    enum class Resize : uint8_t { Done, NotInSplit, TooSmall };
    Resize resize(Node* node, double percent, double minimum);
    // Move one edge of a window by some pixels.
    void drag(Node* node, Direction edge, double pixels, double minimum);
    void grow(Node* node, bool horizontal, double fraction, double minimum);

    void arrange(const Box& area, const Metrics& metrics);
    std::vector<Node*> leaves();

    // A container on its way to another tree.
    struct Shape {
        uint64_t window = 0;
        Layout layout = Layout::Row, split = Layout::Row;
        double share = 0;
        std::vector<Shape> children;
    };
    static Shape shape(const Node& node);
    // Give windows that are already in this tree the shape that they had together before.
    void adopt(const Shape& shape);

  private:
    std::unique_ptr<Node> m_root;
    Node* m_selected = nullptr;
    uint64_t m_clock = 0;
    uint32_t m_ids = 0;

    std::unique_ptr<Node> create();
    std::unique_ptr<Node> detach(Node* node);
    Node* attach(Node* parent, size_t index, std::unique_ptr<Node> node);
    void tidy(Node* container);
    std::unique_ptr<Node> build(const Shape& shape);
    void moveNextTo(Node* node, Node* destination, Direction direction);
    void turn(Node* node, Direction direction);
    void arrange(Node& node, const Box& box, const Metrics& metrics, bool visible);
};

}    // namespace atowm
