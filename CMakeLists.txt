cmake_minimum_required(VERSION 3.22)
project(Y3003Y VERSION 1.0.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(APPLE)
  set(CMAKE_OSX_DEPLOYMENT_TARGET "10.13" CACHE STRING "")
endif()

# JUCE: use -DJUCE_DIR=/path/to/JUCE, else ./JUCE, else fetch 8.0.4
if(DEFINED JUCE_DIR)
  add_subdirectory(${JUCE_DIR} JUCE)
elseif(EXISTS ${CMAKE_CURRENT_SOURCE_DIR}/JUCE/CMakeLists.txt)
  add_subdirectory(JUCE)
else()
  include(FetchContent)
  FetchContent_Declare(JUCE GIT_REPOSITORY https://github.com/juce-framework/JUCE.git GIT_TAG 8.0.4 GIT_SHALLOW TRUE)
  FetchContent_MakeAvailable(JUCE)
endif()

set(Y3003_SOURCES
  Source/PluginProcessor.cpp
  Source/PluginEditor.cpp
  Source/dsp/AcidVoice.cpp
  Source/ui/AgedChrome.cpp)

juce_add_plugin(Y3003y
  COMPANY_NAME "3003-y"
  BUNDLE_ID com.y3003.synth
  PLUGIN_MANUFACTURER_CODE Y3oy
  PLUGIN_CODE Ac3y
  PRODUCT_NAME "3003-y"
  FORMATS VST3 AU Standalone
  IS_SYNTH TRUE
  NEEDS_MIDI_INPUT TRUE
  NEEDS_MIDI_OUTPUT FALSE
  IS_MIDI_EFFECT FALSE
  EDITOR_WANTS_KEYBOARD_FOCUS FALSE
  COPY_PLUGIN_AFTER_BUILD FALSE
  VST3_CATEGORIES Instrument Synth Mono
  AU_MAIN_TYPE kAudioUnitType_MusicDevice)

target_sources(Y3003y PRIVATE ${Y3003_SOURCES})
target_include_directories(Y3003y PRIVATE Source)
target_compile_definitions(Y3003y PUBLIC
  JUCE_WEB_BROWSER=0 JUCE_USE_CURL=0 JUCE_VST3_CAN_REPLACE_VST2=0 JUCE_DISPLAY_SPLASH_SCREEN=0)
target_link_libraries(Y3003y PRIVATE juce::juce_audio_utils juce::juce_dsp
  PUBLIC juce::juce_recommended_config_flags juce::juce_recommended_lto_flags juce::juce_recommended_warning_flags)

# Dev tool: offline audio render + UI snapshot (not part of the plugin)
option(Y3003_BUILD_TOOLS "Build the render/snapshot tool" OFF)
if(Y3003_BUILD_TOOLS)
  juce_add_console_app(Y3003Tool PRODUCT_NAME "Y3003Tool")
  target_sources(Y3003Tool PRIVATE tools/Y3003Tool.cpp ${Y3003_SOURCES})
  target_include_directories(Y3003Tool PRIVATE Source)
  target_compile_definitions(Y3003Tool PRIVATE JucePlugin_Name="3003-y"
    JUCE_WEB_BROWSER=0 JUCE_USE_CURL=0 JUCE_STANDALONE_APPLICATION=1)
  target_link_libraries(Y3003Tool PRIVATE juce::juce_audio_utils juce::juce_dsp juce::juce_recommended_config_flags)
endif()
