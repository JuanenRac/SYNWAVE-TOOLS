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
