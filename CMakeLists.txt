cmake_minimum_required(VERSION 3.27)

project(Dropcord VERSION 0.1.0 LANGUAGES C CXX)

if(NOT WIN32 OR NOT MSVC)
    message(FATAL_ERROR "Dropcord requires Windows with MSVC-compatible build tools.")
endif()

set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

add_library(dropcore STATIC src/cli.cpp src/common.cpp)
target_include_directories(dropcore PUBLIC src)
target_compile_features(dropcore PUBLIC cxx_std_23)
target_compile_definitions(dropcore PUBLIC
    UNICODE _UNICODE NOMINMAX WIN32_LEAN_AND_MEAN _WIN32_WINNT=0x0A00
    DROPCORD_VERSION="${PROJECT_VERSION}")
target_compile_options(dropcore PRIVATE /W4 /permissive- /utf-8 /sdl /guard:cf)

add_executable(drop src/main.cpp)
target_link_libraries(drop PRIVATE dropcore)
target_compile_options(drop PRIVATE /W4 /permissive- /utf-8 /sdl /guard:cf)
target_link_options(drop PRIVATE /guard:cf /Brepro /INCREMENTAL:NO
    /MANIFEST:EMBED "/MANIFESTINPUT:${CMAKE_CURRENT_SOURCE_DIR}/src/drop.manifest")

install(TARGETS drop RUNTIME DESTINATION .)
