// aw2_idle: probe6 safe idle levels for every board output pad except ENCA/ENCB (driven by each top).
// pwm_ch1 = 50% (0x8000 duty = 0 V offset), same 3.8 kHz as probe6.
`default_nettype none
module aw2_idle (
    input  wire        clk,
    input  wire        rst,
    output reg         pwm_ch1,
    output wire        fast_ch1, fast_ch2,
    output wire        afe1_ds, afe1_shcp, afe1_stcp,
    output wire        afe2_ds, afe2_shcp, afe2_stcp,
    output wire        awg_mute, dac_pd, dac_clk,
    output wire [11:0] dac_d
);
    assign fast_ch1  = 1'b0;
    assign fast_ch2  = 1'b0;
    assign afe1_ds   = 1'b0;
    assign afe1_shcp = 1'b0;
    assign afe1_stcp = 1'b0;
    assign afe2_ds   = 1'b0;
    assign afe2_shcp = 1'b0;
    assign afe2_stcp = 1'b0;
    assign awg_mute  = 1'b0;
    assign dac_pd    = 1'b1;
    assign dac_clk   = 1'b0;
    assign dac_d     = 12'h800;
    reg [15:0] pcnt;
    always @(posedge clk) begin
        if (rst) begin pcnt <= 16'h0000; pwm_ch1 <= 1'b0; end
        else begin pcnt <= pcnt + 16'd4; pwm_ch1 <= (pcnt >= 16'h8000); end
    end
endmodule
`default_nettype wire
