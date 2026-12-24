// The rules that shortcuts and `atowm place` rely on. Trees print as Row(1 Tabs(2 *3)).
#include "../src/tree.hpp"

#include <cstdlib>
#include <iostream>
#include <string>

using namespace atowm;

static int failures = 0;

static std::string show(const Node& node, const Node* front) {
    if (node.leaf())
        return (&node == front ? "*" : "") + std::to_string(node.window);
    std::string text = std::string{node.layout == Layout::Row ? "Row" :
                               node.layout == Layout::Column  ? "Column" :
                               node.layout == Layout::Tabs    ? "Tabs" :
                                                                "Stack"} +
        "(";
    for (const auto& child : node.children)
        text += (child == node.children.front() ? "" : " ") + show(*child, front);
    return text + ")";
}

static std::string show(Tree& tree) {
    return show(*tree.root(), tree.root()->activeLeaf());
}

#define EXPECT(actual, expected)                                                                    \
    if (const auto got = (actual); got != (expected)) {                                             \
        std::cerr << __FILE__ << ":" << __LINE__ << ": " << got << ", expected " << expected << "\n"; \
        ++failures;                                                                                 \
    }

static void open(Tree& tree, uint64_t window) {
    tree.insert(window);
    tree.focus(window);
}

static void beside(Tree& tree, uint64_t window, uint64_t anchor, Side side) {
    tree.insert(window, tree.find(anchor), side);
    tree.focus(window);
}

int main() {
    const Metrics plain{.gap = 10, .title = 20, .titleGap = 5};

    {    // New windows open after the focused one. Closing returns to the last neighbour.
        Tree tree(Layout::Row);
        open(tree, 1);
        open(tree, 2);
        tree.focus(1);
        open(tree, 3);
        EXPECT(show(tree), "Row(1 *3 2)");
        EXPECT(tree.remove(3), 1u);
        EXPECT(show(tree), "Row(*1 2)");
    }
    {    // Splits nest, and collapse again when they no longer split anything.
        Tree tree(Layout::Row);
        open(tree, 1);
        open(tree, 2);
        beside(tree, 3, 2, Side::Below);
        EXPECT(show(tree), "Row(1 Column(2 *3))");
        beside(tree, 4, 3, Side::Tab);
        EXPECT(show(tree), "Row(1 Column(2 Tabs(3 *4)))");
        tree.remove(4);
        EXPECT(show(tree), "Row(1 Column(2 Tabs(*3)))");
        tree.remove(2);
        EXPECT(show(tree), "Row(1 Tabs(*3))");
        tree.remove(1);
        EXPECT(show(tree), "Tabs(*3)");
    }
    {    // A lone window's split changes direction instead of nesting.
        Tree tree(Layout::Row);
        open(tree, 1);
        beside(tree, 2, 1, Side::Below);
        EXPECT(show(tree), "Column(1 *2)");
    }
    {    // Moves: swap with a sibling, leave a split at its edge, enter a neighbour, turn the workspace.
        Tree tree(Layout::Row);
        for (uint64_t window : {1, 2, 3})
            open(tree, window);
        EXPECT(tree.move(tree.find(3), Direction::Left), true);
        EXPECT(show(tree), "Row(1 *3 2)");
        EXPECT(tree.move(tree.find(3), Direction::Down), true);
        EXPECT(show(tree), "Column(Row(1 2) *3)");
        EXPECT(tree.move(tree.find(3), Direction::Up), true);
        EXPECT(show(tree), "Row(1 2 *3)");
        EXPECT(tree.move(tree.find(3), Direction::Right), false);
    }
    {    // Moving into a tab group joins it. Moving on leaves it again.
        Tree tree(Layout::Row);
        open(tree, 1);
        beside(tree, 2, 1, Side::Tab);
        beside(tree, 3, 2, Side::Right);
        EXPECT(show(tree), "Tabs(1 Row(2 *3))");
        EXPECT(tree.move(tree.find(3), Direction::Right), true);
        EXPECT(show(tree), "Tabs(1 2 *3)");
        EXPECT(tree.move(tree.find(3), Direction::Down), true);
        EXPECT(show(tree), "Column(Tabs(1 2) *3)");
    }
    {    // Focus goes to the most recent window in a neighbour, and wraps last.
        Tree tree(Layout::Row);
        for (uint64_t window : {1, 2})
            open(tree, window);
        beside(tree, 3, 2, Side::Below);
        tree.focus(1);
        const auto right = tree.neighbour(tree.find(1), Direction::Right);
        EXPECT(right.window->window, 3u);
        const auto left = tree.neighbour(tree.find(1), Direction::Left);
        EXPECT(left.window == nullptr, true);
        EXPECT(left.wrapped->window, 3u);
        EXPECT(tree.neighbour(tree.find(1), Direction::Up).wrapped == nullptr, true);
    }
    {    // Joining a strip in the background never selects the incoming window.
        Tree tree(Layout::Row);
        open(tree, 1);
        beside(tree, 2, 1, Side::Tab);
        beside(tree, 3, 2, Side::Right);
        tree.place(tree.find(3), Side::Tab, tree.find(1));
        EXPECT(show(tree), "Tabs(1 3 *2)");
        tree.insert(4, tree.find(1), Side::Tab);
        EXPECT(show(tree), "Tabs(1 4 3 *2)");
        // Swapping in one strip keeps the selected window selected.
        tree.swap(tree.find(1), tree.find(2));
        EXPECT(show(tree), "Tabs(*2 4 3 1)");
    }
    {    // Selected containers move, split and take new windows as one.
        Tree tree(Layout::Row);
        for (uint64_t window : {1, 2})
            open(tree, window);
        beside(tree, 3, 2, Side::Below);
        EXPECT(tree.selectParent(), true);
        open(tree, 4);
        EXPECT(show(tree), "Row(1 Column(2 3) *4)");
        EXPECT(tree.selected() == nullptr, true);
        tree.focus(3);
        tree.selectParent();
        tree.move(tree.target(), Direction::Left);
        EXPECT(show(tree), "Row(Column(2 *3) 1 4)");
        tree.selectParent();
        EXPECT(tree.selectParent(), false);
        EXPECT(tree.selectChild(), true);
        EXPECT(tree.selectChild(), true);
        EXPECT(tree.selectChild(), false);
    }
    {    // Boxes fill the area exactly, and `resize` keeps the proportions of the rest.
        Tree tree(Layout::Row);
        for (uint64_t window : {1, 2, 3})
            open(tree, window);
        tree.arrange({0, 0, 1000, 500}, plain);
        EXPECT(tree.resize(tree.find(1), 50, 50) == Tree::Resize::Done, true);
        tree.arrange({0, 0, 1000, 500}, plain);
        EXPECT(tree.find(1)->box.w, 490);
        EXPECT(tree.find(3)->box.x + tree.find(3)->box.w, 1000);
        EXPECT(tree.resize(tree.find(1), 99, 50) == Tree::Resize::TooSmall, true);
        tree.drag(tree.find(2), Direction::Right, 45, 50);
        tree.arrange({0, 0, 1000, 500}, plain);
        EXPECT(tree.find(3)->box.w, 200);
        tree.drag(tree.find(2), Direction::Right, 9000, 50);
        tree.arrange({0, 0, 1000, 500}, plain);
        EXPECT(tree.find(3)->box.w, 50);

        tree.arrangeAs(tree.root(), Layout::Tabs);
        tree.arrange({0, 0, 1000, 500}, plain);
        EXPECT(tree.find(3)->content.y, 25);
        EXPECT(tree.find(3)->content.h, 475);
        EXPECT(tree.find(3)->visible && !tree.find(1)->visible, true);
        tree.toggleSplit(tree.root());
        EXPECT(show(tree), "Row(1 2 *3)");
    }
    {    // A container keeps its shape on another workspace.
        Tree from(Layout::Row), to(Layout::Row);
        open(from, 1);
        open(from, 2);
        beside(from, 3, 2, Side::Below);
        beside(from, 4, 3, Side::Tab);
        const auto shape = Tree::shape(*from.find(2)->parent);
        open(to, 9);
        for (uint64_t window : {2, 3, 4})
            to.insert(window);
        to.adopt(shape);
        to.focus(4);
        EXPECT(show(to), "Row(9 Column(2 Tabs(3 *4)))");
    }
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
