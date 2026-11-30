cmake_minimum_required(VERSION 3.24)
set(vaqrin_version_file "${CMAKE_CURRENT_SOURCE_DIR}/VERSION")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${vaqrin_version_file}")
file(READ "${vaqrin_version_file}" vaqrin_version)
string(STRIP "${vaqrin_version}" vaqrin_version)
project(Vaqrin VERSION "${vaqrin_version}" LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(LLVM REQUIRED CONFIG)
option(VAQRIN_REQUIRE_BASELINE "Require the LLVM 20.1.8 design baseline" OFF)
if(NOT LLVM_PACKAGE_VERSION VERSION_EQUAL 20.1.8)
    if(VAQRIN_REQUIRE_BASELINE)
        message(FATAL_ERROR "Vaqrin's LLVM baseline is 20.1.8, found ${LLVM_PACKAGE_VERSION}")
    endif()
    message(STATUS "Vaqrin uses LLVM ${LLVM_PACKAGE_VERSION} (design baseline: 20.1.8)")
endif()
if(LLVM_PACKAGE_VERSION VERSION_LESS 20.1.8)
    message(FATAL_ERROR "Vaqrin requires LLVM 20.1.8 or newer")
endif()

add_executable(vaqc src/driver.cpp src/inputs.cpp src/source.cpp src/syntax_cache.cpp src/tooling.cpp src/parser.cpp src/compiler.cpp src/generic_interface.cpp src/derive_serde.cpp src/c_abi.cpp src/body.cpp src/generator.cpp src/expressions.cpp src/select.cpp src/patterns.cpp src/numeric.cpp src/ctfe.cpp src/stdlib.cpp src/std_bits.cpp src/std_atomic.cpp src/std_thread.cpp src/std_task.cpp)
set_property(SOURCE src/driver.cpp APPEND PROPERTY COMPILE_DEFINITIONS
    "VAQRIN_VERSION=\"${PROJECT_VERSION}\"")
target_include_directories(vaqc SYSTEM PRIVATE ${LLVM_INCLUDE_DIRS})
separate_arguments(llvm_definitions NATIVE_COMMAND "${LLVM_DEFINITIONS}")
target_compile_options(vaqc PRIVATE ${llvm_definitions}
    $<$<CXX_COMPILER_ID:Clang,GNU>:-Wall;-Wextra;-pedantic-errors>)
add_executable(vaqdbg tools/vaqdbg.cpp)
target_include_directories(vaqdbg SYSTEM PRIVATE ${LLVM_INCLUDE_DIRS})
target_compile_options(vaqdbg PRIVATE ${llvm_definitions}
    $<$<CXX_COMPILER_ID:Clang,GNU>:-Wall;-Wextra;-pedantic-errors>)
add_dependencies(vaqdbg vaqc)
option(VAQRIN_USE_LLVM_DYLIB "Prefer the complete LLVM shared library when exported by the SDK" ON)
if(VAQRIN_USE_LLVM_DYLIB AND TARGET LLVM AND "all" IN_LIST LLVM_DYLIB_COMPONENTS)
    target_link_libraries(vaqc PRIVATE LLVM)
    target_link_libraries(vaqdbg PRIVATE LLVM)
else()
    # Installed SDKs can leave LLVM_COMPONENT_LIBS unset, making "all" expand to nothing.
    llvm_map_components_to_libnames(llvm_libs
        Core Support TargetParser BitReader BitWriter Object Passes IPO CodeGen MC Target
        AllTargetsCodeGens AllTargetsDescs AllTargetsInfos)
    target_link_libraries(vaqc PRIVATE ${llvm_libs})
    target_link_libraries(vaqdbg PRIVATE LLVMSupport)
endif()
set(VAQRIN_STDLIB_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/../stdlib")
file(GLOB_RECURSE vaqrin_package_files CONFIGURE_DEPENDS
    RELATIVE "${VAQRIN_STDLIB_SOURCE}" "${VAQRIN_STDLIB_SOURCE}/*.vqr")
set(VAQRIN_STDLIB_BUILD "${CMAKE_CURRENT_BINARY_DIR}/share/vaqrin/stdlib")
file(GLOB_RECURSE staged_packages RELATIVE "${VAQRIN_STDLIB_BUILD}" "${VAQRIN_STDLIB_BUILD}/*.vqr")
foreach(staged_file IN LISTS staged_packages)
    if(NOT staged_file IN_LIST vaqrin_package_files)
        file(REMOVE "${VAQRIN_STDLIB_BUILD}/${staged_file}")
    endif()
endforeach()
foreach(package_file IN LISTS vaqrin_package_files)
    configure_file("${VAQRIN_STDLIB_SOURCE}/${package_file}"
        "${VAQRIN_STDLIB_BUILD}/${package_file}" COPYONLY)
endforeach()
install(DIRECTORY "${VAQRIN_STDLIB_SOURCE}/" DESTINATION share/vaqrin/stdlib
    FILES_MATCHING PATTERN "*.vqr")
set(VAQRIN_RUNTIME_FILES
    runtime/reactor_linux.h
    runtime/tasks.c
    runtime/io_posix.cpp
    runtime/decimal.cpp
    runtime/process_posix.cpp
    runtime/net_posix.cpp
    runtime/tls_openssl.cpp
    runtime/http2_nghttp2.cpp
    runtime/gzip_zlib.cpp
    runtime/crypto_openssl.cpp
)
foreach(runtime_file IN LISTS VAQRIN_RUNTIME_FILES)
    get_filename_component(runtime_name "${runtime_file}" NAME)
    configure_file("${runtime_file}"
        "${CMAKE_CURRENT_BINARY_DIR}/share/vaqrin/runtime/${runtime_name}" COPYONLY)
endforeach()
install(FILES ${VAQRIN_RUNTIME_FILES} DESTINATION share/vaqrin/runtime)

install(TARGETS vaqc vaqdbg RUNTIME DESTINATION bin)
install(PROGRAMS tools/protoc-gen-vaqrin DESTINATION bin)
install(FILES UNICODE-LICENSE DESTINATION share/licenses/vaqc)

include(CTest)
if(BUILD_TESTING)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    add_test(NAME vaqc-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-generator-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/generator_acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-container-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/coll_acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-io-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/io_acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-io-v2-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/io_v2_acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-io-static COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/io_static_validation.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-container-static COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/coll_static_audit.py)
    add_test(NAME vaqc-stdlib-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/stdlib_acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-protocol-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/protocol_acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-editor-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/editor_acceptance.py $<TARGET_FILE:vaqc>)
    add_test(NAME vaqc-debug-acceptance COMMAND ${Python3_EXECUTABLE}
        ${CMAKE_CURRENT_SOURCE_DIR}/tests/debug_acceptance.py $<TARGET_FILE:vaqc>)
    set_tests_properties(vaqc-editor-acceptance PROPERTIES TIMEOUT 40)
    set_tests_properties(vaqc-debug-acceptance PROPERTIES TIMEOUT 50)
endif()
