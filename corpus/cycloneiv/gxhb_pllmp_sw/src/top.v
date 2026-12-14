module top(input clk, input clk1, input sw, output q0, output l);
  wire [4:0] c;
  reg q0r; always @(posedge c[0]) q0r <= ~q0r;
  assign q0 = q0r;
  altpll #(
    .operation_mode("NO_COMPENSATION"),
    .pll_type("AUTO"),
    .compensate_clock("UNUSED"),
    .inclk0_input_frequency(20000),
    .clk0_multiply_by(2),
    .clk0_divide_by(1),
    .clk0_phase_shift("0"),
    .clk0_duty_cycle(50),
    .bandwidth_type("AUTO"),
    .port_clkswitch("PORT_USED"),
    .switch_over_type("MANUAL"),
    .inclk1_input_frequency(20000),
    .intended_device_family("Cyclone IV GX"),
    .lpm_type("altpll")
  ) pll (
    .inclk({clk1, clk}), .clk(c), .locked(l), .clkswitch(sw));
endmodule
