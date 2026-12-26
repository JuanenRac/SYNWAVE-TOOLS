# =============================================================================
# SYNWAVE - src/native/CMakeLists.txt
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
# The native programs of the developer tools. libfaad2 is not needed to build: it is loaded at run time when installed.
#
#     cmake -S src/native -B build/native -DCMAKE_BUILD_TYPE=Release && cmake --build build/native
cmake_minimum_required(VERSION 3.16)
project(synwave_tools_native LANGUAGES C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

add_executable(synwave-rx rx/main.c rx/common.c rx/fic.c rx/layer2.c rx/dabplus.c rx/pad.c rx/sound.c rx/pft.c rx/rs.c rx/udp.c)
if(MSVC)
  message(FATAL_ERROR "synwave-rx is built with GCC or Clang")
endif()
target_compile_options(synwave-rx PRIVATE -Wall -Wextra -Werror)
# The synthesis filter is written to be turned into vector instructions.
set_source_files_properties(rx/layer2.c PROPERTIES COMPILE_OPTIONS "-O3;-fno-math-errno")
if(NOT WIN32)
  target_link_libraries(synwave-rx PRIVATE ${CMAKE_DL_LIBS} m)
endif()
install(TARGETS synwave-rx RUNTIME DESTINATION bin)

# The whole receiver as one installation: synwave-rx, the Python programs and the command `synwave-tools`, whose player
# decodes with the synwave-rx installed beside it. `cmake --install` puts it in a prefix; on Linux `cpack` makes a Debian
# package of it (and a .tar.gz).
if(UNIX)
  install(DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/../synwave_tools" DESTINATION lib/synwave-tools
          PATTERN "__pycache__" EXCLUDE)
  install(PROGRAMS synwave-tools.sh DESTINATION bin RENAME synwave-tools)

  file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/../../pyproject.toml" version_line REGEX "^version = ")
  string(REGEX MATCH "[0-9]+(\\.[0-9]+)+" CPACK_PACKAGE_VERSION "${version_line}")
  set(CPACK_PACKAGE_NAME synwave-tools)
  set(CPACK_PACKAGE_VENDOR "JuanenRac")
  set(CPACK_PACKAGE_CONTACT "JuanenRac <electrohobby3d@gmail.com>")
  set(CPACK_PACKAGE_DESCRIPTION_SUMMARY "SYNWAVE receiver and stream tools (data streams only, no radio)")
  set(CPACK_PACKAGING_INSTALL_PREFIX /usr)
  set(CPACK_GENERATOR "DEB;TGZ")
  set(CPACK_DEBIAN_FILE_NAME DEB-DEFAULT)
  set(CPACK_DEBIAN_PACKAGE_DEPENDS "python3 (>= 3.11)")
  set(CPACK_DEBIAN_PACKAGE_SHLIBDEPS ON)
  set(CPACK_DEBIAN_PACKAGE_RECOMMENDS "libfaad2, python3-numpy")
  include(CPack)
endif()
