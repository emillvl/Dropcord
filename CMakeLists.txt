cmake_minimum_required(VERSION 3.28)

project(Dropcord VERSION 0.2.1 LANGUAGES C CXX)

if(NOT WIN32 OR NOT MSVC)
    message(FATAL_ERROR "Dropcord requires Windows with MSVC-compatible build tools.")
endif()

set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
include(cmake/Dependencies.cmake)

add_library(dropcore STATIC
    src/app.cpp src/cli.cpp src/clipboard.cpp src/common.cpp src/dash.cpp src/discovery.cpp
    src/download.cpp src/hls.cpp src/http.cpp src/media.cpp src/metadata.cpp src/mux.cpp src/platforms.cpp
    src/resolve.cpp src/storage.cpp src/streams.cpp)
target_include_directories(dropcore PUBLIC src)
target_compile_features(dropcore PUBLIC cxx_std_23)
target_compile_definitions(dropcore PUBLIC
    UNICODE _UNICODE NOMINMAX WIN32_LEAN_AND_MEAN _WIN32_WINNT=0x0A00
    DROPCORD_VERSION="${PROJECT_VERSION}")
target_compile_options(dropcore PRIVATE /W4 /permissive- /utf-8 /sdl /guard:cf)
target_link_libraries(dropcore PUBLIC CURL::libcurl PRIVATE
    lexbor_static nlohmann_json::nlohmann_json ole32 shell32 shlwapi user32 windowscodecs ws2_32 xmllite)

add_executable(drop src/main.cpp)
target_link_libraries(drop PRIVATE dropcore)
target_compile_options(drop PRIVATE /W4 /permissive- /utf-8 /sdl /guard:cf)
target_link_options(drop PRIVATE /guard:cf /Brepro /INCREMENTAL:NO
    /MANIFEST:EMBED "/MANIFESTINPUT:${CMAKE_CURRENT_SOURCE_DIR}/src/drop.manifest")

install(TARGETS drop RUNTIME DESTINATION .)
install(FILES README.md COMPATIBILITY.md DEPENDENCIES.md ACCEPTANCE.md PERFORMANCE.md RELEASE_NOTES.md
    DESTINATION .)
install(FILES "${curl_SOURCE_DIR}/COPYING" DESTINATION licenses RENAME curl.txt)
install(FILES "${lexbor_SOURCE_DIR}/LICENSE" DESTINATION licenses RENAME lexbor.txt)
install(FILES "${lexbor_SOURCE_DIR}/NOTICE" DESTINATION licenses RENAME lexbor-notice.txt)
install(FILES "${nlohmann_json_SOURCE_DIR}/LICENSE.MIT" DESTINATION licenses RENAME nlohmann-json.txt)

option(DROPCORD_TESTS "Build Dropcord's test suite" ON)
option(DROPCORD_ANALYZE "Run MSVC static analysis on Dropcord sources" OFF)
if(DROPCORD_ANALYZE)
    target_compile_options(dropcore PRIVATE /analyze /analyze:external-)
    target_compile_options(drop PRIVATE /analyze)
endif()

if(DROPCORD_TESTS)
    enable_testing()
    add_executable(drop-unit tests/unit.cpp)
    target_link_libraries(drop-unit PRIVATE dropcore nlohmann_json::nlohmann_json)
    target_compile_options(drop-unit PRIVATE /W4 /permissive- /utf-8 /sdl)
    add_test(NAME drop-unit COMMAND drop-unit)

    find_program(DROPCORD_PWSH NAMES pwsh)
    find_program(DROPCORD_NODE NAMES node)
    if(DROPCORD_PWSH AND DROPCORD_NODE)
        add_test(NAME drop-http COMMAND "${DROPCORD_PWSH}" -NoProfile -File
            "${PROJECT_SOURCE_DIR}/tests/integration.ps1" -Drop "$<TARGET_FILE:drop>" -Resolvers)
        set_tests_properties(drop-http PROPERTIES TIMEOUT 60)
    endif()

    set(DROPCORD_TEST_FFMPEG "" CACHE FILEPATH "Optional ffmpeg.exe for stream fixtures and tests")
    if(DROPCORD_PWSH AND DROPCORD_NODE AND DROPCORD_TEST_FFMPEG)
        set(stream_fixtures "${CMAKE_CURRENT_BINARY_DIR}/fixtures")
        get_filename_component(ffmpeg_folder "${DROPCORD_TEST_FFMPEG}" DIRECTORY)
        add_test(NAME drop-stream-fixtures COMMAND "${DROPCORD_PWSH}" -NoProfile -File
            "${PROJECT_SOURCE_DIR}/tests/make-stream-fixtures.ps1"
            -FFmpeg "${DROPCORD_TEST_FFMPEG}" -Destination "${stream_fixtures}")
        set_tests_properties(drop-stream-fixtures PROPERTIES FIXTURES_SETUP stream_media TIMEOUT 60)
        add_test(NAME drop-streams COMMAND "${DROPCORD_PWSH}" -NoProfile -File
            "${PROJECT_SOURCE_DIR}/tests/integration.ps1" -Drop "$<TARGET_FILE:drop>" -Resolvers -Streams
            -FFprobe "${ffmpeg_folder}/ffprobe.exe")
        set_tests_properties(drop-streams PROPERTIES TIMEOUT 90 FIXTURES_REQUIRED stream_media
            ENVIRONMENT "DROPCORD_FFMPEG=${DROPCORD_TEST_FFMPEG};DROPCORD_FIXTURE_MEDIA=${stream_fixtures}")
    endif()
endif()
