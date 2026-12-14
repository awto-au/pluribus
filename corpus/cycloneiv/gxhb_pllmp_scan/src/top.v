module top(input clk, input sck, input sce, input sda, input cfg, output q0, output l);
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
    .port_scanclk("PORT_USED"),
    .port_scanclkena("PORT_USED"),
    .port_scandata("PORT_USED"),
    .port_configupdate("PORT_USED"),
    .intended_device_family("Cyclone IV GX"),
    .lpm_type("altpll")
  ) pll (
    .inclk({1'b0, clk}), .clk(c), .locked(l), .scanclk(sck), .scanclkena(sce), .scandata(sda), .configupdate(cfg));
endmodule
