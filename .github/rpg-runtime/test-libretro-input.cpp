#include "OSD/libretro/CLibretroInputSystem.h"
#include "OSD/libretro/CoreOptionsTypes.h"
#include <cstdio>

namespace {
int16_t analog[2][16]{};
int16_t digital[2][16]{};
int failures = 0;

void poll() {}

int16_t state(unsigned port, unsigned device, unsigned index, unsigned id)
{
    if (port >= 2 || id >= 16)
        return 0;
    if (device == RETRO_DEVICE_JOYPAD)
        return digital[port][id];
    if (device == RETRO_DEVICE_ANALOG && index == RETRO_DEVICE_INDEX_ANALOG_BUTTON)
        return analog[port][id];
    return 0;
}

void expect(int actual, int expected, const char *message)
{
    if (actual == expected)
        return;
    std::fprintf(stderr, "%s: expected %d, got %d\n", message, expected, actual);
    ++failures;
}
}

retro_input_poll_t input_poll_cb = poll;
retro_input_state_t input_state_cb = state;
retro_log_printf_t log_cb = nullptr;
bool g_cabinet_controls_enabled[2]{};
bool g_star_wars_invert_x = false;
CoreOptions g_options{};

int main()
{
    CLibretroInputSystem input;
    input.Poll();
    expect(input.GetJoyAxisValue(0, AXIS_RZ), 0, "released accelerator");
    expect(input.GetJoyAxisValue(0, AXIS_Z), 0, "released brake");

    // EmulatorJS simulate_input supplies digital L2/R2 while its analog-button
    // channel is zero. Exercise the production Poll path used by the Web core.
    digital[0][RETRO_DEVICE_ID_JOYPAD_R2] = 1;
    digital[1][RETRO_DEVICE_ID_JOYPAD_L2] = 1;
    input.Poll();
    expect(input.GetJoyAxisValue(0, AXIS_RZ), 32767, "digital-only accelerator");
    expect(input.GetJoyAxisValue(0, AXIS_Z), 0, "other pedal stays released");
    expect(input.GetJoyAxisValue(1, AXIS_Z), 32767, "P2 digital-only brake");
    expect(input.GetJoyAxisValue(1, AXIS_RZ), 0, "other port stays released");

    analog[0][RETRO_DEVICE_ID_JOYPAD_R2] = 12345;
    analog[1][RETRO_DEVICE_ID_JOYPAD_L2] = 23456;
    input.Poll();
    expect(input.GetJoyAxisValue(0, AXIS_RZ), 12345, "analog accelerator retains travel");
    expect(input.GetJoyAxisValue(1, AXIS_Z), 23456, "analog brake retains travel");

    digital[0][RETRO_DEVICE_ID_JOYPAD_R2] = 0;
    digital[1][RETRO_DEVICE_ID_JOYPAD_L2] = 0;
    analog[0][RETRO_DEVICE_ID_JOYPAD_R2] = 0;
    analog[1][RETRO_DEVICE_ID_JOYPAD_L2] = 0;
    input.Poll();
    expect(input.GetJoyAxisValue(0, AXIS_RZ), 0, "accelerator release after press");
    expect(input.GetJoyAxisValue(1, AXIS_Z), 0, "brake release after press");
    if (!failures)
        std::puts("Libretro pedal input: PASS");
    return failures ? 1 : 0;
}
