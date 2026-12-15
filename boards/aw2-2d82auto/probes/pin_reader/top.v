// pin_reader: 66 pads as plain inputs, synced into SPI regs 0x20..0x28 (level) and 0x30..0x38 (toggled since clear).
// Write any byte to reg 0x1F clears the latches. Bit i = i-th pad in ascending pin number (see README).
`default_nettype none
module pin_top (
    input  wire        clk_in, spi_cs_n,
    inout  wire        spi_sck, spi_miso, spi_mosi,
    input  wire [65:0] p
);
    wire clk, clkos, clkop, rst, lock_sync;
    wire [5:0] rd_adr; wire wr_stb; wire [5:0] wr_adr; wire [7:0] wr_dat;
    reg  [7:0] user_rd;
    aw2_core #(.PROBE_ID(8'h12)) core (
        .clk_in(clk_in), .spi_cs_n(spi_cs_n), .spi_sck(spi_sck), .spi_miso(spi_miso), .spi_mosi(spi_mosi),
        .clk(clk), .clkos(clkos), .clkop(clkop), .rst(rst), .lock_sync(lock_sync),
        .rd_adr(rd_adr), .user_rd(user_rd), .wr_stb(wr_stb), .wr_adr(wr_adr), .wr_dat(wr_dat));

    reg [65:0] s1, s2, prev, latch;
    reg        primed;
    wire       clr = wr_stb && wr_adr == 6'h1F;
    always @(posedge clk) begin
        s1 <= p; s2 <= s1;
        if (rst) begin primed <= 1'b0; latch <= 66'd0; prev <= 66'd0; end
        else begin
            prev <= s2; primed <= 1'b1;
            if (clr) latch <= 66'd0;
            else if (primed) latch <= latch | (s2 ^ prev);
        end
    end
    wire [71:0] lv = {6'd0, s2};
    wire [71:0] lt = {6'd0, latch};
    always @* begin
        case (rd_adr)
            6'h20: user_rd = lv[7:0];    6'h21: user_rd = lv[15:8];  6'h22: user_rd = lv[23:16];
            6'h23: user_rd = lv[31:24];  6'h24: user_rd = lv[39:32]; 6'h25: user_rd = lv[47:40];
            6'h26: user_rd = lv[55:48];  6'h27: user_rd = lv[63:56]; 6'h28: user_rd = lv[71:64];
            6'h30: user_rd = lt[7:0];    6'h31: user_rd = lt[15:8];  6'h32: user_rd = lt[23:16];
            6'h33: user_rd = lt[31:24];  6'h34: user_rd = lt[39:32]; 6'h35: user_rd = lt[47:40];
            6'h36: user_rd = lt[55:48];  6'h37: user_rd = lt[63:56]; 6'h38: user_rd = lt[71:64];
            default: user_rd = 8'h00;
        endcase
    end
endmodule
`default_nettype wire
