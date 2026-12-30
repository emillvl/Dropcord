include(FetchContent)

function(dropcord_dependency name archive url checksum)
    set(staged "${PROJECT_SOURCE_DIR}/.tools/sources/${archive}")
    if(EXISTS "${staged}")
        set(url "${staged}")
    endif()
    FetchContent_Declare(${name}
        URL "${url}"
        URL_HASH "SHA256=${checksum}"
        TLS_VERIFY TRUE
        DOWNLOAD_EXTRACT_TIMESTAMP FALSE
        EXCLUDE_FROM_ALL)
endfunction()

set(BUILD_SHARED_LIBS OFF)
set(BUILD_STATIC_LIBS ON)
set(BUILD_CURL_EXE OFF)
set(BUILD_TESTING OFF)
set(BUILD_EXAMPLES OFF)
set(BUILD_LIBCURL_DOCS OFF)
set(BUILD_MISC_DOCS OFF)
set(ENABLE_CURL_MANUAL OFF)
set(CURL_DISABLE_INSTALL ON)
set(CURL_STATIC_CRT ON)
set(CURL_USE_SCHANNEL ON)
set(CURL_USE_OPENSSL OFF)
set(USE_WIN32_IDN ON)
set(USE_LIBIDN2 OFF)
set(USE_NGHTTP2 OFF)
set(CURL_USE_LIBPSL OFF)
set(CURL_USE_LIBSSH2 OFF)
set(CURL_ZLIB OFF)
set(CURL_BROTLI OFF)
set(CURL_ZSTD OFF)
set(ENABLE_THREADED_RESOLVER ON)
set(ENABLE_UNIX_SOCKETS OFF)
foreach(_feature IN ITEMS DICT DOH FILE FTP GOPHER IMAP IPFS LDAP LDAPS MQTT POP3 RTSP
                          SMB SMTP TELNET TFTP WEBSOCKETS HTTP_AUTH COOKIES)
    set(CURL_DISABLE_${_feature} ON)
endforeach()
dropcord_dependency(curl curl-8.24.0.tar.xz
    "https://github.com/curl/curl/releases/download/curl-8_24_0/curl-8.24.0.tar.xz"
    "fc2186817a3966cc99567da5d7284bcd5ed0538d654a634f666ebeeeebe4b174")

set(LEXBOR_BUILD_SHARED OFF)
set(LEXBOR_BUILD_STATIC ON)
set(LEXBOR_INSTALL_HEADERS OFF)
dropcord_dependency(lexbor lexbor-3.0.0.tar.gz
    "https://api.github.com/repos/lexbor/lexbor/tarball/refs/tags/v3.0.0"
    "05f7d212a897e72024e33e3f9519eab9e3b3f367c0772005f24072d6e3a67c12")

set(JSON_BuildTests OFF)
set(JSON_Install OFF)
dropcord_dependency(nlohmann_json json-3.12.0.tar.xz
    "https://github.com/nlohmann/json/releases/download/v3.12.0/json.tar.xz"
    "42f6e95cad6ec532fd372391373363b62a14af6d771056dbfc86160e6dfff7aa")

FetchContent_MakeAvailable(curl lexbor nlohmann_json)
target_compile_options(lexbor_static PRIVATE /utf-8)
