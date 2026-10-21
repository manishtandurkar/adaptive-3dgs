cmake_minimum_required(VERSION 3.16)
project(adaptive_policy LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(adaptive_policy STATIC src/adaptive_policy.cpp)
target_include_directories(adaptive_policy PUBLIC include)
if(MSVC)
    target_compile_options(adaptive_policy PRIVATE /W4)
else()
    target_compile_options(adaptive_policy PRIVATE -Wall -Wextra -Wpedantic)
endif()

enable_testing()
add_executable(test_policy tests/test_policy.cpp)
target_include_directories(test_policy PRIVATE third_party)
target_link_libraries(test_policy PRIVATE adaptive_policy)
add_test(NAME test_policy COMMAND test_policy)
