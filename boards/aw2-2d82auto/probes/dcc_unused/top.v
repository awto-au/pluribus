// dcc_unused: edge counter on a 125 MHz (CLKOS) clock, reached through an explicit DCCA (dcc_cfg.vh: USE_DCC)
// or directly (implicit DCC, unprogrammed). Edges per 1024-clk window read over SPI.
`default_nettype none
`include "dcc_cfg.vh"
module dcc_top (
    input  wire        clk_in, spi_cs_n,
    inout  wire        spi_sck, spi_miso, spi_mosi,
    output wire        enca, encb,
    output wire        pwm_ch1, fast_ch1, fast_ch2,
    output wire        afe1_ds, afe1_shcp, afe1_stcp, afe2_ds, afe2_shcp, afe2_stcp,
    output wire        awg_mute, dac_pd, dac_clk,
    output wire [11:0] dac_d
);
    wire clk, clkos, clkop, rst, lock_sync;
    wire [5:0] rd_adr; wire wr_stb; wire [5:0] wr_adr; wire [7:0] wr_dat;
    reg  [7:0] user_rd;
    aw2_core #(.PROBE_ID(8'h14)) core (
        .clk_in(clk_in), .spi_cs_n(spi_cs_n), .spi_sck(spi_sck), .spi_miso(spi_miso), .spi_mosi(spi_mosi),
        .clk(clk), .clkos(clkos), .clkop(clkop), .rst(rst), .lock_sync(lock_sync),
        .rd_adr(rd_adr), .user_rd(user_rd), .wr_stb(wr_stb), .wr_adr(wr_adr), .wr_dat(wr_dat));
    aw2_idle idle (.clk(clk), .rst(rst), .pwm_ch1(pwm_ch1), .fast_ch1(fast_ch1), .fast_ch2(fast_ch2),
        .afe1_ds(afe1_ds), .afe1_shcp(afe1_shcp), .afe1_stcp(afe1_stcp),
        .afe2_ds(afe2_ds), .afe2_shcp(afe2_shcp), .afe2_stcp(afe2_stcp),
        .awg_mute(awg_mute), .dac_pd(dac_pd), .dac_clk(dac_clk), .dac_d(dac_d));
    ODDRXE oddr_a (.D0(1'b1), .D1(1'b0), .SCLK(clkos), .RST(1'b0), .Q(enca));
    ODDRXE oddr_b (.D0(1'b0), .D1(1'b1), .SCLK(clkos), .RST(1'b0), .Q(encb));

`ifdef USE_DCC
    wire dclk;
    DCCA dcc_u (.CLKI(clkos), .CE(1'b1), .CLKO(dclk));
`else
    wire dclk = clkos;
`endif
    // free-running counter in dclk, gray-coded across to clk
    reg [15:0] cnt = 16'd0;
    reg [15:0] gray = 16'd0;
    always @(posedge dclk) begin cnt <= cnt + 16'd1; gray <= cnt ^ (cnt >> 1); end
    reg [15:0] g1, g2;
    always @(posedge clk) begin g1 <= gray; g2 <= g1; end
    function [15:0] g2b(input [15:0] g);
        integer i; reg [15:0] b;
        begin b[15] = g[15]; for (i = 14; i >= 0; i = i - 1) b[i] = b[i+1] ^ g[i]; g2b = b; end
    endfunction
    reg [9:0]  win;
    reg [15:0] prev, delta;
    reg [7:0]  nwin;
    always @(posedge clk) begin
        if (rst) begin win <= 10'd0; prev <= 16'd0; delta <= 16'd0; nwin <= 8'd0; end
        else begin
            win <= win + 10'd1;
            if (win == 10'd1023) begin
                delta <= g2b(g2) - prev; prev <= g2b(g2); nwin <= nwin + 8'd1;
            end
        end
    end
    always @* begin
        case (rd_adr)
            6'h20: user_rd = delta[7:0];
            6'h21: user_rd = delta[15:8];
            6'h22: user_rd = nwin;
            default: user_rd = 8'h00;
        endcase
    end
endmodule
`default_nettype wire
