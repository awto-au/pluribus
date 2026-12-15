// oddr_polarity: ODDRXE SCLK = clkos2 vs ~clkos2 drives D0=1 D1=0 onto ENCA (pin 65); the pad is read back
// by fabric flops at three phases and counted over a 255-clk window. Variant chosen by oddr_cfg.vh.
`default_nettype none
`include "oddr_cfg.vh"
module oddr_top (
    input  wire        clk_in, spi_cs_n,
    inout  wire        spi_sck, spi_miso, spi_mosi,
    inout  wire        enca,
    output wire        encb,
    output wire        pwm_ch1, fast_ch1, fast_ch2,
    output wire        afe1_ds, afe1_shcp, afe1_stcp, afe2_ds, afe2_shcp, afe2_stcp,
    output wire        awg_mute, dac_pd, dac_clk,
    output wire [11:0] dac_d
);
    wire clk, clkos, clkop, rst, lock_sync;
    wire [5:0] rd_adr; wire wr_stb; wire [5:0] wr_adr; wire [7:0] wr_dat;
    reg  [7:0] user_rd;
    aw2_core #(.PROBE_ID(8'h13)) core (
        .clk_in(clk_in), .spi_cs_n(spi_cs_n), .spi_sck(spi_sck), .spi_miso(spi_miso), .spi_mosi(spi_mosi),
        .clk(clk), .clkos(clkos), .clkop(clkop), .rst(rst), .lock_sync(lock_sync),
        .rd_adr(rd_adr), .user_rd(user_rd), .wr_stb(wr_stb), .wr_adr(wr_adr), .wr_dat(wr_dat));
    aw2_idle idle (.clk(clk), .rst(rst), .pwm_ch1(pwm_ch1), .fast_ch1(fast_ch1), .fast_ch2(fast_ch2),
        .afe1_ds(afe1_ds), .afe1_shcp(afe1_shcp), .afe1_stcp(afe1_stcp),
        .afe2_ds(afe2_ds), .afe2_shcp(afe2_shcp), .afe2_stcp(afe2_stcp),
        .awg_mute(awg_mute), .dac_pd(dac_pd), .dac_clk(dac_clk), .dac_d(dac_d));

    // ENCB as probe6 (125 MHz, D0=0 D1=1 on clkos)
    ODDRXE oddr_b (.D0(1'b0), .D1(1'b1), .SCLK(clkos), .RST(1'b0), .Q(encb));

`ifdef ODDR_SCLK_INV
    wire oddr_sclk = ~clk;
`else
    wire oddr_sclk = clk;
`endif
    wire oddr_q, pad_i;
    ODDRXE oddr_a (.D0(1'b1), .D1(1'b0), .SCLK(oddr_sclk), .RST(1'b0), .Q(oddr_q));
    BB bb_enca (.I(oddr_q), .T(1'b0), .O(pad_i), .B(enca));

    // pad samples: posedge clk (t0), negedge clk (t0+8 ns), posedge clkop one 250 MHz tick earlier (t0-4 ns)
    reg s_pos, s_neg, s_op, s_op_a, s_op_b;
    always @(posedge clk)    s_pos <= pad_i;
    always @(negedge clk)    s_neg <= pad_i;
    always @(posedge clkop)  s_op  <= pad_i;
    always @(posedge clk)    begin s_op_a <= s_op; s_op_b <= s_op_a; end

    reg [7:0] win;
    reg [7:0] c_pos, c_neg, c_op, a_pos, a_neg, a_op;
    reg [7:0] r_pos, r_neg, r_op, r_win;
    always @(posedge clk) begin
        if (rst) begin
            win <= 8'd0; c_pos <= 8'd0; c_neg <= 8'd0; c_op <= 8'd0; r_win <= 8'd0;
            r_pos <= 8'd0; r_neg <= 8'd0; r_op <= 8'd0;
        end else if (win == 8'd254) begin
            win <= 8'd0; r_win <= r_win + 8'd1;
            r_pos <= c_pos + s_pos; r_neg <= c_neg + s_neg; r_op <= c_op + s_op_b;
            c_pos <= 8'd0; c_neg <= 8'd0; c_op <= 8'd0;
        end else begin
            win <= win + 8'd1;
            c_pos <= c_pos + s_pos; c_neg <= c_neg + s_neg; c_op <= c_op + s_op_b;
        end
    end
    always @* begin
        case (rd_adr)
            6'h20: user_rd = r_win;
            6'h21: user_rd = r_pos;
            6'h22: user_rd = r_neg;
            6'h23: user_rd = r_op;
            6'h24: user_rd = {5'd0, s_op_b, s_neg, s_pos};
            default: user_rd = 8'h00;
        endcase
    end
endmodule
`default_nettype wire
