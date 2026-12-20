cmake_minimum_required(VERSION 3.22)
project(SmpakEngine VERSION 0.4.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(APPLE)
  set(CMAKE_OSX_DEPLOYMENT_TARGET "10.13" CACHE STRING "")
endif()

# Engine core + its tests/simulator need no JUCE.
add_executable(smpak_core_tests tests/core_tests.cpp)
add_executable(smpak_sim tools/smpak_sim.cpp)

option(SMPAK_CORE_ONLY "Only build the engine core tests and simulator" OFF)
if(SMPAK_CORE_ONLY)
  return()
endif()

# JUCE: -DJUCE_DIR=/path/to/JUCE, else ./JUCE, else fetch 8.0.4 (same as 3003-y)
if(DEFINED JUCE_DIR)
  add_subdirectory(${JUCE_DIR} JUCE)
elseif(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/JUCE/CMakeLists.txt)
  add_subdirectory(JUCE)
else()
  include(FetchContent)
  FetchContent_Declare(JUCE GIT_REPOSITORY https://github.com/juce-framework/JUCE.git GIT_TAG 8.0.4 GIT_SHALLOW TRUE)
  FetchContent_MakeAvailable(JUCE)
endif()

juce_add_plugin(SmpakEngine
  COMPANY_NAME "smpak"
  BUNDLE_ID io.github.midaswall619.smpak.engine
  PLUGIN_MANUFACTURER_CODE Smpk
  PLUGIN_CODE SmEn
  PRODUCT_NAME "smpak Engine"
  VERSION 0.4.0
  FORMATS VST3 AU Standalone
  IS_SYNTH TRUE
  NEEDS_MIDI_INPUT TRUE
  NEEDS_MIDI_OUTPUT TRUE
  IS_MIDI_EFFECT FALSE
  EDITOR_WANTS_KEYBOARD_FOCUS FALSE
  COPY_PLUGIN_AFTER_BUILD FALSE
  VST3_CATEGORIES Instrument External
  AU_MAIN_TYPE kAudioUnitType_MusicDevice)

target_sources(SmpakEngine PRIVATE src/PluginProcessor.cpp src/PluginEditor.cpp)
target_include_directories(SmpakEngine PRIVATE src core)
target_compile_definitions(SmpakEngine PUBLIC
  JUCE_WEB_BROWSER=0 JUCE_USE_CURL=0 JUCE_VST3_CAN_REPLACE_VST2=0 JUCE_DISPLAY_SPLASH_SCREEN=0
  _USE_MATH_DEFINES=1)
target_link_libraries(SmpakEngine PRIVATE juce::juce_audio_utils
  PUBLIC juce::juce_recommended_config_flags juce::juce_recommended_lto_flags juce::juce_recommended_warning_flags)

# Dev tool: renders the editor to PNG (CI screenshots). Not part of the plug-in.
option(SMPAK_BUILD_SNAPSHOT "Build the editor snapshot tool" OFF)
if(SMPAK_BUILD_SNAPSHOT)
  juce_add_console_app(SmpakSnapshot PRODUCT_NAME "SmpakSnapshot")
  target_sources(SmpakSnapshot PRIVATE tools/SmpakSnapshot.cpp src/PluginProcessor.cpp src/PluginEditor.cpp)
  target_include_directories(SmpakSnapshot PRIVATE src core)
  target_compile_definitions(SmpakSnapshot PRIVATE JucePlugin_Name="smpak Engine"
    JUCE_WEB_BROWSER=0 JUCE_USE_CURL=0 JUCE_STANDALONE_APPLICATION=1 _USE_MATH_DEFINES=1)
  target_link_libraries(SmpakSnapshot PRIVATE juce::juce_audio_utils juce::juce_recommended_config_flags)
endif()
