project('atowm-hyprland-plugin', 'cpp',
  version: '0.1.0',
  default_options: ['cpp_std=c++26', 'warning_level=2', 'buildtype=release'],
)

test('tree', executable('tree-test', 'src/tree.cpp', 'tests/tree.cpp'))

shared_module('atowm-hyprland',
  'src/awake.cpp',
  'src/commands.cpp',
  'src/input.cpp',
  'src/launch.cpp',
  'src/main.cpp',
  'src/style.cpp',
  'src/tiles.cpp',
  'src/titles.cpp',
  'src/tree.cpp',
  cpp_args: ['-DATOWM_VERSION="' + meson.project_version() + '"', '-Wno-unused-parameter'],
  dependencies: [
    dependency('hyprland').partial_dependency(compile_args: true, includes: true),
    dependency('pangocairo'),
  ],
  # Hyprland's globals are inline variables. They must stay visible, or the plugin gets its own.
  install: true,
)
