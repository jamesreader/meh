# meh-shell: the MEH. UI (Qt WebEngine, transparent) over embedded libmpv, in one window.
# Built on the TV box by `make deploy`; see docs/PLAN.md, Phase 2.
cmake_minimum_required(VERSION 3.21)
project(meh-shell LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 6.5 REQUIRED COMPONENTS Gui Quick OpenGL WebEngineQuick)
find_package(PkgConfig REQUIRED)
pkg_check_modules(MPV REQUIRED IMPORTED_TARGET mpv)

qt_standard_project_setup(REQUIRES 6.5)
qt_add_executable(meh-shell main.cpp mpvitem.cpp mpvitem.h)
qt_add_qml_module(meh-shell URI Meh VERSION 1.0 QML_FILES Main.qml)
target_link_libraries(meh-shell PRIVATE Qt6::Gui Qt6::Quick Qt6::OpenGL Qt6::WebEngineQuick PkgConfig::MPV)
