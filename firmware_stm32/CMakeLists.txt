cmake_minimum_required(VERSION 3.20)

set(CMAKE_TOOLCHAIN_FILE "${CMAKE_CURRENT_SOURCE_DIR}/cmake/arm-none-eabi.cmake")
project(rk3576_telemetry C ASM)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_EXTENSIONS ON)

set(TP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/third_party")
set(TINYUSB_DIR "${TP_DIR}/tinyusb")
set(CMSIS_F4_DIR "${TP_DIR}/cmsis_device_f4")
set(CMSIS_CORE_DIR "${TP_DIR}/cmsis_core/CMSIS/Core/Include")

set(TARGET_NAME rk3576_telemetry)

add_executable(${TARGET_NAME}.elf
    src/main.c
    src/board.c
    src/ili9341_fsmc.c
    src/font8x16.c
    src/telemetry.c
    src/ui_dashboard.c
    src/usb_descriptors.c
    ${CMSIS_F4_DIR}/Source/Templates/gcc/startup_stm32f407xx.s
    ${TINYUSB_DIR}/src/tusb.c
    ${TINYUSB_DIR}/src/common/tusb_fifo.c
    ${TINYUSB_DIR}/src/device/usbd.c
    ${TINYUSB_DIR}/src/device/usbd_control.c
    ${TINYUSB_DIR}/src/class/cdc/cdc_device.c
    ${TINYUSB_DIR}/src/portable/synopsys/dwc2/dcd_dwc2.c
)

target_include_directories(${TARGET_NAME}.elf PRIVATE
    inc
    ${CMSIS_CORE_DIR}
    ${CMSIS_F4_DIR}/Include
    ${TINYUSB_DIR}/src
)

target_compile_definitions(${TARGET_NAME}.elf PRIVATE
    STM32F407xx
    CFG_TUSB_MCU=OPT_MCU_STM32F4
    HSE_VALUE=8000000U
)

target_compile_options(${TARGET_NAME}.elf PRIVATE
    -Os
    -g3
)

target_link_options(${TARGET_NAME}.elf PRIVATE
    -T${CMAKE_CURRENT_SOURCE_DIR}/STM32F407VETx_FLASH.ld
    -Wl,-Map=${CMAKE_CURRENT_BINARY_DIR}/${TARGET_NAME}.map
)

add_custom_command(TARGET ${TARGET_NAME}.elf POST_BUILD
    COMMAND ${CMAKE_OBJCOPY} -O binary $<TARGET_FILE:${TARGET_NAME}.elf> ${CMAKE_CURRENT_BINARY_DIR}/${TARGET_NAME}.bin
    COMMAND ${CMAKE_OBJCOPY} -O ihex   $<TARGET_FILE:${TARGET_NAME}.elf> ${CMAKE_CURRENT_BINARY_DIR}/${TARGET_NAME}.hex
    COMMAND ${CMAKE_SIZE} $<TARGET_FILE:${TARGET_NAME}.elf>
    COMMENT "Generating .bin/.hex and printing firmware size"
)
