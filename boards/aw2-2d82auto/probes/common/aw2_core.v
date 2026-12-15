// aw2_core: probe6 (awto-scope diamond-probe probe_top.v) PLL + EFB user-SPI slave + WISHBONE engine.
// Framing unchanged: read [A0][reg] -> dummy bytes until != FF -> 00 marker -> data; write [A8][reg][data...].
// PLL carries ICP_CURRENT=7 LPF_RESISTOR=8 (LOCK proven on silicon, pluribus#100).
`default_nettype none
module aw2_core (
    input  wire        clk_in,      // pin 1, 25 MHz
    input  wire        spi_cs_n,    // pin 27
    inout  wire        spi_sck,     // pin 31
    inout  wire        spi_miso,    // pin 32
    inout  wire        spi_mosi,    // pin 49
    output wire        clk,         // CLKOS2 62.5 MHz, WB/engine clock
    output wire        clkos,       // 125 MHz
    output wire        clkop,       // 250 MHz
    output wire        rst,
    output wire        lock_sync,
    output wire [5:0]  rd_adr,      // register address being fetched
    input  wire [7:0]  user_rd,     // user register data for rd_adr (combinational)
    output reg         wr_stb,      // 1 clk: SPI write of wr_dat to wr_adr
    output reg  [5:0]  wr_adr,
    output reg  [7:0]  wr_dat
);
    parameter [7:0] PROBE_ID = 8'h00;
    wire clkos2_w, clkos_w, clkop_w, clkintfb, pll_lock;
    wire [7:0] pllc_dato, pll_dati;
    wire [4:0] pllc_adr;
    wire pllc_clk, pllc_rst, pllc_stb, pllc_we, pll_ack;
    EHXPLLJ #(
        .CLKI_DIV(1), .CLKFB_DIV(10),
        .CLKOP_DIV(2), .CLKOS_DIV(4), .CLKOS2_DIV(8), .CLKOS3_DIV(2),
        .CLKOP_ENABLE("ENABLED"), .CLKOS_ENABLE("ENABLED"),
        .CLKOS2_ENABLE("ENABLED"), .CLKOS3_ENABLE("ENABLED"),
        .CLKOP_CPHASE(1), .CLKOS_CPHASE(3), .CLKOS2_CPHASE(7), .CLKOS3_CPHASE(1),
        .CLKOP_FPHASE(0), .CLKOS_FPHASE(0), .CLKOS2_FPHASE(0), .CLKOS3_FPHASE(0),
        .FEEDBK_PATH("INT_DIVD"),         .PLL_USE_WB("ENABLED"), .STDBY_ENABLE("DISABLED"),
        .PLLRST_ENA("DISABLED"), .MRST_ENA("DISABLED"), .DPHASE_SOURCE("DISABLED"),
        .PLL_LOCK_MODE(0), .INTFB_WAKE("DISABLED")
    ) pll (
        .CLKI(clk_in), .CLKFB(clkintfb), .PHASESEL1(1'b0), .PHASESEL0(1'b0),
        .PHASEDIR(1'b0), .PHASESTEP(1'b0), .LOADREG(1'b0),
        .STDBY(1'b0), .PLLWAKESYNC(1'b0), .RST(1'b0), .RESETM(1'b0), .RESETC(1'b0),
        .RESETD(1'b0), .ENCLKOP(1'b1), .ENCLKOS(1'b1), .ENCLKOS2(1'b1), .ENCLKOS3(1'b1),
        .PLLCLK(pllc_clk), .PLLRST(pllc_rst), .PLLSTB(pllc_stb), .PLLWE(pllc_we),
        .PLLADDR4(pllc_adr[4]), .PLLADDR3(pllc_adr[3]), .PLLADDR2(pllc_adr[2]),
        .PLLADDR1(pllc_adr[1]), .PLLADDR0(pllc_adr[0]),
        .PLLDATI7(pllc_dato[7]), .PLLDATI6(pllc_dato[6]), .PLLDATI5(pllc_dato[5]), .PLLDATI4(pllc_dato[4]),
        .PLLDATI3(pllc_dato[3]), .PLLDATI2(pllc_dato[2]), .PLLDATI1(pllc_dato[1]), .PLLDATI0(pllc_dato[0]),
        .PLLDATO7(pll_dati[7]), .PLLDATO6(pll_dati[6]), .PLLDATO5(pll_dati[5]), .PLLDATO4(pll_dati[4]),
        .PLLDATO3(pll_dati[3]), .PLLDATO2(pll_dati[2]), .PLLDATO1(pll_dati[1]), .PLLDATO0(pll_dati[0]),
        .PLLACK(pll_ack),
        .CLKOP(clkop_w), .CLKOS(clkos_w), .CLKOS2(clkos2_w), .CLKOS3(),
        .LOCK(pll_lock), .INTLOCK(), .REFCLK(), .CLKINTFB(clkintfb)
    ) /* synthesis ICP_CURRENT="7" LPF_RESISTOR="8" FREQUENCY_PIN_CLKI="25.000000" FREQUENCY_PIN_CLKOP="250.000000" FREQUENCY_PIN_CLKOS="125.000000" FREQUENCY_PIN_CLKOS2="62.500000" FREQUENCY_PIN_CLKOS3="250.000000" */;
    assign clk = clkos2_w;
    assign clkos = clkos_w;
    assign clkop = clkop_w;

    reg [3:0] por = 4'd0;
    always @(posedge clk_in) if (!por[3]) por <= por + 4'd1;
    reg [1:0] rst_s = 2'b11;
    always @(posedge clk) rst_s <= {rst_s[0], ~por[3]};
    assign rst = rst_s[1];
    reg [1:0] lock_s = 2'b00;
    always @(posedge clk) lock_s <= {lock_s[0], pll_lock};
    assign lock_sync = lock_s[1];

    reg [7:0] scratch [0:3];
    function [7:0] rd_byte(input [5:0] a);
        case (a)
            6'h00: rd_byte = {lock_s[1], 7'h00};
            6'h05: rd_byte = "A";
            6'h06: rd_byte = "W";
            6'h07: rd_byte = "2";
            6'h08: rd_byte = "P";
            6'h09: rd_byte = "R";
            6'h0A: rd_byte = "O";
            6'h0B: rd_byte = 8'h01;
            6'h0C: rd_byte = PROBE_ID;
            6'h10: rd_byte = scratch[0];
            6'h11: rd_byte = scratch[1];
            6'h12: rd_byte = scratch[2];
            6'h13: rd_byte = scratch[3];
            default: rd_byte = user_rd;
        endcase
    endfunction

    // ---- WISHBONE master engine ----
    reg        wb_cyc, wb_we;
    reg  [7:0] wb_adr, wb_dato, wb_rdat;
    wire [7:0] wb_dati;
    wire       wb_ack;
    reg  [1:0] bs;
    reg        go, go_we;
    reg  [7:0] go_adr, go_dat;
    wire       done = (bs == 2'd2);

    always @(posedge clk) begin
        if (rst) begin
            bs <= 2'd0; wb_cyc <= 1'b0; wb_we <= 1'b0;
        end else case (bs)
            2'd0: if (go) begin
                      wb_cyc <= 1'b1; wb_we <= go_we; wb_adr <= go_adr; wb_dato <= go_dat;
                      bs <= 2'd1;
                  end
            2'd1: if (wb_ack) begin
                      wb_cyc <= 1'b0; wb_we <= 1'b0; wb_rdat <= wb_dati; bs <= 2'd2;
                  end
            default: bs <= 2'd0;
        endcase
    end

    // SPI core register addresses (TN-02163 table 9.1); SPISR: TRDY = bit 4, RRDY = bit 3
    localparam [7:0] A_CR1 = 8'h55, A_CR2 = 8'h56, A_TXDR = 8'h59, A_SR = 8'h5A, A_RXDR = 8'h5B;

    reg [2:0] cs_s;
    always @(posedge clk) cs_s <= {cs_s[1:0], spi_cs_n};
    wire cs_idle = cs_s[1];
    wire cs_fall = cs_s[2] & ~cs_s[1];

    localparam [2:0]
        S_INIT = 3'd0, S_RDSR = 3'd1, S_DEC = 3'd2, S_WAIT = 3'd3,
        S_RXP  = 3'd4, S_TXD  = 3'd5, S_REARM = 3'd6;
    localparam [2:0] F_CMD = 3'd0, F_ARD = 3'd1, F_AWR = 3'd2, F_RD = 3'd3, F_WR = 3'd4, F_IGN = 3'd5;

    reg [2:0] st;
    reg [2:0] fs;
    reg [1:0] init_i;
    reg [5:0] ptr;
    reg       dirty;
    reg [1:0] idle_polls;

    assign rd_adr = ptr;
    always @(posedge clk) begin
        go <= 1'b0; wr_stb <= 1'b0;
        if (rst) begin
            st <= S_INIT; init_i <= 2'd0; fs <= F_CMD; dirty <= 1'b0; ptr <= 6'd0; idle_polls <= 2'd0;
            scratch[0] <= 8'h00; scratch[1] <= 8'h00; scratch[2] <= 8'h00; scratch[3] <= 8'h00;
        end else begin
            case (st)
            S_INIT: if (bs == 2'd0 && !go) begin
                go <= 1'b1; go_we <= 1'b1;
                if (init_i == 2'd0) begin go_adr <= A_CR2; go_dat <= 8'h20; end  // slave, SDBRE, mode 0, MSB first
                else                begin go_adr <= A_CR1; go_dat <= 8'h80; end  // SPE
                init_i <= init_i + 2'd1;
                st <= S_WAIT;
            end
            S_WAIT: if (done) st <= (init_i == 2'd1) ? S_INIT : S_RDSR;
            S_RDSR: if (bs == 2'd0 && !go) begin
                if (cs_idle && dirty && idle_polls == 2'd2) begin
                    go <= 1'b1; go_we <= 1'b1; go_adr <= A_CR2; go_dat <= 8'h20;  // core reset flushes TX/RX
                    dirty <= 1'b0; idle_polls <= 2'd0; fs <= F_CMD; st <= S_REARM;
                end else begin
                    go <= 1'b1; go_we <= 1'b0; go_adr <= A_SR; go_dat <= 8'h00; st <= S_DEC;
                end
            end
            S_REARM: if (done) st <= S_RDSR;
            S_DEC: if (done) begin
                st <= S_RDSR;
                if (fs == F_RD && !cs_idle && wb_rdat[4]) begin
                    go <= 1'b1; go_we <= 1'b1; go_adr <= A_TXDR; go_dat <= rd_byte(ptr);
                    ptr <= ptr + 6'd1; st <= S_TXD; idle_polls <= 2'd0;
                end else if (wb_rdat[3]) begin
                    go <= 1'b1; go_we <= 1'b0; go_adr <= A_RXDR; go_dat <= 8'h00; st <= S_RXP; idle_polls <= 2'd0;
                end else if (cs_idle) begin
                    if (idle_polls != 2'd2) idle_polls <= idle_polls + 2'd1;
                end else
                    idle_polls <= 2'd0;
            end
            S_TXD: if (done) st <= S_RDSR;
            S_RXP: if (done) begin
                dirty <= 1'b1;
                st    <= S_RDSR;
                case (fs)
                    F_CMD: fs <= (wb_rdat == 8'hA0) ? F_ARD : (wb_rdat == 8'hA8) ? F_AWR : F_IGN;
                    F_ARD: begin ptr <= wb_rdat[5:0]; fs <= F_RD; end
                    F_AWR: begin ptr <= wb_rdat[5:0]; fs <= F_WR; end
                    F_WR: begin
                        case (ptr)
                            6'h10: scratch[0] <= wb_rdat;
                            6'h11: scratch[1] <= wb_rdat;
                            6'h12: scratch[2] <= wb_rdat;
                            6'h13: scratch[3] <= wb_rdat;
                            default: ;
                        endcase
                        wr_stb <= 1'b1; wr_adr <= ptr; wr_dat <= wb_rdat;
                        ptr <= ptr + 6'd1;
                    end
                    default: ;
                endcase
            end
            default: st <= S_INIT;
            endcase
            if (cs_fall) begin fs <= F_CMD; idle_polls <= 2'd0; end
        end
    end

    // ---- user SPI pads: EFB SCK/MISO/MOSI ports must reach the shared SPI pins (TN-02163 s9, ds s2.15.2) ----
    wire sck_i, sck_o, sck_en, miso_i, miso_o, miso_en, mosi_i, mosi_o, mosi_en;
    // SPI*EN drives T directly (tristate polarity); an inverter here sets TSMUX=INV in the pad tile, V07 has none
    BB bb_sck  (.I(sck_o),  .T(sck_en),  .O(sck_i),  .B(spi_sck));
    BB bb_miso (.I(miso_o), .T(miso_en), .O(miso_i), .B(spi_miso));
    BB bb_mosi (.I(mosi_o), .T(mosi_en), .O(mosi_i), .B(spi_mosi));

    // ---- EFB: hardened user SPI slave, WISHBONE into fabric ----
    EFB #(
        .EFB_I2C1("DISABLED"), .EFB_I2C2("DISABLED"), .EFB_SPI("ENABLED"),
        .EFB_TC("DISABLED"), .EFB_UFM("DISABLED"),
        .EFB_WB_CLK_FREQ("62.5"), .DEV_DENSITY("1200L"),
        .SPI_MODE("SLAVE"), .SPI_LSB_FIRST("DISABLED"), .SPI_CLK_INV("DISABLED"),
        .SPI_PHASE_ADJ("DISABLED"), .SPI_SLAVE_HANDSHAKE("DISABLED"), .SPI_CLK_DIVIDER(1)
    ) efb (
        .WBCLKI(clk), .WBRSTI(1'b0), .WBCYCI(wb_cyc), .WBSTBI(wb_cyc), .WBWEI(wb_we),
        .WBADRI7(wb_adr[7]), .WBADRI6(wb_adr[6]), .WBADRI5(wb_adr[5]), .WBADRI4(wb_adr[4]),
        .WBADRI3(wb_adr[3]), .WBADRI2(wb_adr[2]), .WBADRI1(wb_adr[1]), .WBADRI0(wb_adr[0]),
        .WBDATI7(wb_dato[7]), .WBDATI6(wb_dato[6]), .WBDATI5(wb_dato[5]), .WBDATI4(wb_dato[4]),
        .WBDATI3(wb_dato[3]), .WBDATI2(wb_dato[2]), .WBDATI1(wb_dato[1]), .WBDATI0(wb_dato[0]),
        .WBDATO7(wb_dati[7]), .WBDATO6(wb_dati[6]), .WBDATO5(wb_dati[5]), .WBDATO4(wb_dati[4]),
        .WBDATO3(wb_dati[3]), .WBDATO2(wb_dati[2]), .WBDATO1(wb_dati[1]), .WBDATO0(wb_dati[0]),
        .WBACKO(wb_ack),
        .PLL0DATI7(pll_dati[7]), .PLL0DATI6(pll_dati[6]), .PLL0DATI5(pll_dati[5]), .PLL0DATI4(pll_dati[4]),
        .PLL0DATI3(pll_dati[3]), .PLL0DATI2(pll_dati[2]), .PLL0DATI1(pll_dati[1]), .PLL0DATI0(pll_dati[0]), .PLL0ACKI(pll_ack),
        .PLLCLKO(pllc_clk), .PLLRSTO(pllc_rst), .PLL0STBO(pllc_stb), .PLLWEO(pllc_we),
        .PLLADRO4(pllc_adr[4]), .PLLADRO3(pllc_adr[3]), .PLLADRO2(pllc_adr[2]), .PLLADRO1(pllc_adr[1]), .PLLADRO0(pllc_adr[0]),
        .PLLDATO7(pllc_dato[7]), .PLLDATO6(pllc_dato[6]), .PLLDATO5(pllc_dato[5]), .PLLDATO4(pllc_dato[4]),
        .PLLDATO3(pllc_dato[3]), .PLLDATO2(pllc_dato[2]), .PLLDATO1(pllc_dato[1]), .PLLDATO0(pllc_dato[0]),
        .PLL1DATI7(1'b0), .PLL1DATI6(1'b0), .PLL1DATI5(1'b0), .PLL1DATI4(1'b0),
        .PLL1DATI3(1'b0), .PLL1DATI2(1'b0), .PLL1DATI1(1'b0), .PLL1DATI0(1'b0), .PLL1ACKI(1'b0),
        .SPISCKI(sck_i), .SPIMISOI(miso_i), .SPIMOSII(mosi_i), .SPISCSN(spi_cs_n),
        .SPISCKO(sck_o), .SPISCKEN(sck_en), .SPIMISOO(miso_o), .SPIMISOEN(miso_en),
        .SPIMOSIO(mosi_o), .SPIMOSIEN(mosi_en),
        .TCCLKI(1'b0), .TCRSTN(1'b1), .TCIC(1'b0), .UFMSN(1'b1)
    );
endmodule
`default_nettype wire
