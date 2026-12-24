// Connects a workspace's tree to Hyprland.
#pragma once

#include <unordered_map>

#include <hyprland/src/layout/algorithm/TiledAlgorithm.hpp>
#include <hyprland/src/layout/target/Target.hpp>

#include "desktop.hpp"
#include "tree.hpp"

namespace atowm {

class Tiles : public ::Layout::ITiledAlgorithm {
  public:
    using Target = SP<::Layout::ITarget>;

    Tiles();
    ~Tiles() override;

    void newTarget(Target target) override;
    void movedTarget(Target target, std::optional<Vector2D> focalPoint = std::nullopt) override;
    void removeTarget(Target target) override;
    void resizeTarget(const Vector2D& delta, Target target, ::Layout::eRectCorner corner) override;
    void recalculate(::Layout::eRecalculateReason reason) override;
    void swapTargets(Target a, Target b) override;
    void moveTargetInDirection(Target target, Math::eDirection direction, bool silent) override;
    Target getNextCandidate(Target old) override;
    std::optional<std::string> layoutName() const override { return "atowm"; }

    Tree& tree() { return m_tree; }
    PHLWORKSPACE workspace() const;

    // Move windows to their places in the tree, and hide the tabs behind others.
    void apply();
    void focused(uint64_t id);
    void selectionChanged();
    // Draw the titles again.
    void damage();

    static Tiles* of(const PHLWORKSPACE& workspace);
    static Tiles* of(const PHLWINDOW& window);
    static const std::vector<Tiles*>& all();

  private:
    Tree m_tree;
    std::unordered_map<uint64_t, WP<::Layout::ITarget>> m_targets;
    uint64_t m_next = 0;
    bool m_applying = false;

    void insert(const Target& target);
    void drop(const Target& target, const Vector2D& point);
    void decorate();
};

// A window opens in the background unless it is the one that someone asked for.
void bring(const PHLWINDOW& window, Desktop::eFocusReason reason);

}    // namespace atowm
