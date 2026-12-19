cmake_minimum_required(VERSION 3.22.1)
project(aiquantx_runtime LANGUAGES C CXX)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

include(FetchContent)

# Reproducible upstream pin. The source is fetched at build time; no inference
# server is used by the installed application.
set(LLAMA_CPP_REV "7b923e60af99239b876f33c192b736623ab573cf" CACHE STRING "Pinned llama.cpp v1.2.0 commit")
if(DEFINED FETCHCONTENT_SOURCE_DIR_LLAMA_CPP AND NOT FETCHCONTENT_SOURCE_DIR_LLAMA_CPP STREQUAL "")
    execute_process(
        COMMAND git -C "${FETCHCONTENT_SOURCE_DIR_LLAMA_CPP}" rev-parse HEAD
        RESULT_VARIABLE LLAMA_CPP_GIT_RESULT
        OUTPUT_VARIABLE LLAMA_CPP_ACTUAL_REV
        OUTPUT_STRIP_TRAILING_WHITESPACE
        ERROR_VARIABLE LLAMA_CPP_GIT_ERROR
    )
    if(NOT LLAMA_CPP_GIT_RESULT EQUAL 0)
        message(FATAL_ERROR "Local llama.cpp source is not a readable Git checkout: ${LLAMA_CPP_GIT_ERROR}")
    endif()
    if(NOT LLAMA_CPP_ACTUAL_REV STREQUAL LLAMA_CPP_REV)
        message(FATAL_ERROR "Local llama.cpp revision mismatch: expected ${LLAMA_CPP_REV}, got ${LLAMA_CPP_ACTUAL_REV}")
    endif()
endif()
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(LLAMA_BUILD_COMMON ON CACHE BOOL "" FORCE)
set(LLAMA_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(LLAMA_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(LLAMA_BUILD_SERVER OFF CACHE BOOL "" FORCE)
set(LLAMA_BUILD_TOOLS OFF CACHE BOOL "" FORCE)
set(LLAMA_BUILD_APP OFF CACHE BOOL "" FORCE)
set(LLAMA_BUILD_UI OFF CACHE BOOL "" FORCE)
set(LLAMA_CONNECT OFF CACHE BOOL "" FORCE)
set(LLAMA_BUILD_IS_DEV OFF CACHE BOOL "" FORCE)
set(GGML_NATIVE OFF CACHE BOOL "" FORCE)
set(GGML_CPU_KLEIDIAI OFF CACHE BOOL "" FORCE)
set(GGML_OPENMP OFF CACHE BOOL "" FORCE)
set(GGML_LLAMAFILE OFF CACHE BOOL "" FORCE)
set(LLAMA_OPENSSL OFF CACHE BOOL "" FORCE)
set(LLAMA_SUBPROCESS OFF CACHE BOOL "" FORCE)
set(GGML_VULKAN OFF CACHE BOOL "" FORCE)
set(GGML_CUDA OFF CACHE BOOL "" FORCE)
set(GGML_METAL OFF CACHE BOOL "" FORCE)
set(GGML_SYCL OFF CACHE BOOL "" FORCE)
set(GGML_RPC OFF CACHE BOOL "" FORCE)

# Fetch the immutable source archive rather than cloning the full Git history.
# The archive hash pins the exact source bytes as well as the commit identifier.
set(LLAMA_CPP_ARCHIVE_SHA256 "f9de435f3b356d0be32198a3db551c100dcf2f6a4c85afb9c0f69a986a422fc0")
FetchContent_Declare(
    llama_cpp
    URL      "https://github.com/ggml-org/llama.cpp/archive/${LLAMA_CPP_REV}.tar.gz"
    URL_HASH SHA256=${LLAMA_CPP_ARCHIVE_SHA256}
)
FetchContent_MakeAvailable(llama_cpp)

add_library(aiquantx_runtime SHARED native-lib.cpp)
find_library(log-lib log)
find_library(android-lib android)
target_compile_features(aiquantx_runtime PRIVATE cxx_std_20)
target_link_options(aiquantx_runtime PRIVATE "-Wl,-z,max-page-size=16384")
target_include_directories(aiquantx_runtime PRIVATE "${llama_cpp_SOURCE_DIR}/common")
target_compile_options(aiquantx_runtime PRIVATE -Wall -Wextra -Wno-deprecated-declarations)
target_link_libraries(aiquantx_runtime PRIVATE llama-common llama ${log-lib} ${android-lib})
