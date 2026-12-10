#include "MiniModule_SystemConfig.h"
/*LCD displaying characters*/
const char DisplayCharSymbol[DisplayChar_SIZE] = {
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
    'A', 'b', 'C', 'd', 'E', 'F', 'H', 'J', 'L', 'n', 'o', 'P',
    'q', 'r', 'U', '-'};

/** 7-Segment setting code of aforementioned LCD displaying characters **/
const uint8_t DisplayCharCode[DisplayChar_SIZE] = {
    0x7E, 0x30, 0x6D, 0x79, 0x33, 0x5B, 0x5F, 0x72, 0x7F, 0x7B,
    0x77, 0x1F, 0x4E, 0x3D, 0x4F, 0x47, 0x37, 0x38, 0xE, 0x15, 0x1D, 0x67,
    0x73, 0x5, 0x3E, 0x1};
//=================================================================================================
/** present function is used to query  7-Segment setting code of LCD display character. **/
uint8_t LCD_SEG_DisplayCharQuery(char symbol)
{
    uint8_t digit = (uint8_t)symbol;
    uint8_t code = 0, cnt = 0, FindFlag = 0, rtv = 0;

    if (digit <= 9)
    {
        code     = digit;
        FindFlag = 1;
    }
    else
    {
        for (cnt = 10; cnt < DisplayChar_SIZE; cnt++)
        {
            if (digit == DisplayCharSymbol[cnt])
            {
                code     = cnt;
                FindFlag = 1;
                break;
            }
        }
    }
    if (FindFlag)
        rtv = DisplayCharCode[code];
    else
        rtv = 0;

    return rtv;
}
//=================================================================================================
/*Present function is used to initialize structure stSYS_STATUS. */
void SYS_STATUS_Init(stSYS_STATUS *pSS, uint16_t Version_Code)
{
    pSS->Header = SYS_STATUS_HEADER;
    pSS->Tail   = SYS_STATUS_TAIL;

    pSS->FWversion     = Version_Code;
    pSS->DistOffset    = 0;
    pSS->Vbd_mv        = 0;
    pSS->SPAD_ctrl_row = 0x3F; //0b00111111;
    pSS->SPAD_ctrl_col = 0x1F; //0b00001111;
    pSS->LD5ns_setting = 0xFF;
    pSS->LD2ns_setting = 0xFF;
    pSS->VLD           = 30000;
    pSS->VLD_CRD       = 10000;
    pSS->INF_tof0      = 0;
    pSS->INF_tof1      = 0;
    pSS->LaserClass    = class_na;
    pSS->DistUnit      = Meter; //Yard;
    pSS->RangMd        = AccurateMd;
    pSS->MeasureType   = SingleMeasure;
    pSS->TargetMode    = TgtMd_FIRST;
}
//=================================================================================================
/*Present function is used to check strucure stSYS_STATUS. */
uint8_t SYS_STATUS_Check(stSYS_STATUS *pSS)
{
    if (pSS->Header == SYS_STATUS_HEADER && pSS->Tail == SYS_STATUS_TAIL)
        return 1;
    else
        return 0;
}

//=================================================================================================
//command-line interface setction
//=================================================================================================

stCmdLineQueue CmdLineQueue[CmdLineQueue_SIZE], *pCmdLineQueue = (stCmdLineQueue *)&CmdLineQueue[0];

stCmdLine_PARM CmdLine_PARM, *pCmdLine_PARM = (stCmdLine_PARM *)&CmdLine_PARM;

const char CmdList[CmdList_NUM][Cmd_Char_NUM] = {
    {'r', 'k'}, //range key
    {'m', 'k'}, //mode  key
    {'r', 'p'}, //rang  key keep pressing
    {'r', 'r'}, //range key released
    {'r', 'b'}, //reboot
    {'d', 'i'}, //Detailed Information
    {'d', 'f'}, //enable or disable detailed flow
    {'v', 'q'}, //version query: "SP56622 EVK(version)"
    {'p', 'w'}, //enable/disable automatic shutdown function
    {'m', 'e'}, //print SYS_STATUS
    {'e', 'g'}  //swtich operation flow
};

//=================================================================================================
/**
*\*\name    CmdLine_Init
*\*\fun     Initialization CmdLine
*\*\param   none
*\*\return  none
**/
void CmdLine_Init(void)
{
    CmdLineQueue_Init();
    CmdLine_PARM_Init(pCmdLine_PARM);
}
//=================================================================================================
/**
*\*\name    CmdLineQueue_Init
*\*\fun     Initialization CmdLineQueue for store UART commands.
*\*\param   none
*\*\return  none
**/
void CmdLineQueue_Init(void)
{
    uint8_t cnt = 0;

    for (cnt = 0; cnt < CmdLineQueue_SIZE - 1; cnt++)
    {
        CmdLineQueue[cnt].next     = &CmdLineQueue[cnt + 1];
        CmdLineQueue[cnt + 1].prev = &CmdLineQueue[cnt];
        CmdLineQueue[cnt].Index    = cnt;
        CmdLineQueue[cnt].Dat      = 0;
    }
    CmdLineQueue[CmdLineQueue_SIZE - 1].next = &CmdLineQueue[0];
    CmdLineQueue[0].prev                     = &CmdLineQueue[CmdLineQueue_SIZE - 1];

    CmdLineQueue[CmdLineQueue_SIZE - 1].Dat   = 0;
    CmdLineQueue[CmdLineQueue_SIZE - 1].Index = CmdLineQueue_SIZE - 1;

    pCmdLineQueue = &CmdLineQueue[0];
}
//=================================================================================================
/**
*\*\name    CmdLine_PARM_Init
*\*\fun     Present function initializes the strucure "pCL".
*\*\param   stCmdLine_PARM  *pCL : Stored command data and command type
*\*\return  none
**/
void CmdLine_PARM_Init(stCmdLine_PARM *pCL)
{
    pCL->CmdReg[0] = 0;
    pCL->CmdReg[1] = 0;
    pCL->CmdType   = CL_VOID;
    pCL->NewCmd    = 0;
}
//=================================================================================================
/**
*\*\name    CmdType_Determine
*\*\fun     Determine the command type from stCmdLine_PARM
*\*\param   stCmdLine_PARM  *pCL : Stored command data and command type
*\*\return  none
**/
void CmdType_Determine(stCmdLine_PARM *pCL)
{
    uint8_t cnt = 0;

    pCL->CmdType = CL_VOID;

    for (cnt = 0; cnt < CmdList_NUM; cnt++)
    {
        if ((pCL->CmdReg[0] == CmdList[cnt][0]) && (pCL->CmdReg[1] == CmdList[cnt][1]))
        {
            pCL->CmdType = cnt;
            break;
        }
    }
}
//=================================================================================================
/**
*\*\name    CmdType_Dump
*\*\fun     Print CmdType via UART
*\*\param   stCmdLine_PARM* pCL : Stored command data and command type
*\*\return  none
**/
//uint32_t CmdLineCnt=0;
void CmdType_Dump(stCmdLine_PARM *pCL)
{
    //printf("CmdLineCnt:%d\r\n",CmdLineCnt++);
    switch (pCL->CmdType)
    {
    case CL_RK:
        printf("Enter Range Key\r\n");
        break;
    case CL_MK:
        printf("Enter Mode Key\r\n");
        break;
    case CL_RP:
        printf("Enter Range Key Holding\r\n");
        break;
    case CL_RR:
        printf("Enter Rangke Key Released\r\n");
        break;
    case CL_RB:
        printf("Enter Reboot\r\n");
        break;
    case CL_DI:
        printf("Enter Detailed Information\r\n");
    case CL_DF:
        printf("Enter Detailed Flow\r\n");
        break;
    case CL_VQ:
        printf("Version Query\r\n");
        break;
    case CL_PW:
        printf("Enable/Disable automatic shutdown function\r\n");
        break;
    case CL_ME:
        printf("Memory Query\r\n");
        break;
    case CL_EG:
        printf("Enter EG Key\r\n");
        break;
    default:
        break;
    }
}
//=================================================================================================
//command-pack interface setction
//=================================================================================================
#if defined(CmdPack_Mode)
extern stCmdPack_PARM CmdPack_PARM, *pCmdPack_PARM;
#endif

//=================================================================================================
//command interface setction
//=================================================================================================
/**
*\*\name    Cmd_Init
*\*\fun     Receive UART data for commands.
*\*\param   Rx: The received data byte.
*\*\return  none
**/
void Cmd_Init(void)
{
    CmdLine_Init();

#if defined(CmdPack_Mode)
    CmdPack_PARM_Init(pCmdPack_PARM);
#endif
}
//=================================================================================================
/**
*\*\name    USART_Reception_Callback
*\*\fun     Receive UART data for commands.
*\*\param   Rx: The received data byte.
*\*\return  none
**/

void USART_Reception_Callback(uint8_t Rx)
{
    stCmdLineQueue *ptr = pCmdLineQueue;

#if defined(CmdPack_Mode)
    CmdPack_PARM.Rx = Rx;
    CmdPack_Decode(pCmdPack_PARM);
    
    if (CmdPack_PARM.CmdLine_En)
    {
        pCmdLineQueue->Dat = Rx;
        if (pCmdLineQueue->Dat == NewLine)
        {
            //printf("New line is detected\n");
            ptr                    = pCmdLineQueue->prev;
            CmdLine_PARM.CmdReg[1] = ptr->Dat;
            ptr                    = ptr->prev;
            CmdLine_PARM.CmdReg[0] = ptr->Dat;

            CmdType_Determine(pCmdLine_PARM);
            if (CmdLine_PARM.CmdType != CL_VOID)
            {
                CmdLine_PARM.NewCmd   = 1;
                CmdPack_PARM.SendPack = 0;
                CmdPack_PARM.CmdClass = CC_CmdLine;
            }
            else
            {
                printf("invalid command\r\n");
            }
        }
        pCmdLineQueue = pCmdLineQueue->next;
    }

    CmdPack_PARM.Rx_prev = Rx;

#else
    pCmdLineQueue->Dat = Rx;
    if (pCmdLineQueue->Dat == NewLine)
    {
        //printf("New line is detected\n");
        ptr                    = pCmdLineQueue->prev;
        CmdLine_PARM.CmdReg[1] = ptr->Dat;
        ptr                    = ptr->prev;
        CmdLine_PARM.CmdReg[0] = ptr->Dat;

        CmdType_Determine(pCmdLine_PARM);
        if (CmdLine_PARM.CmdType != CL_VOID)
        {
            CmdLine_PARM.NewCmd = 1;
        }
        else
        {
            printf("invalid command\r\n");
        }
    }
    pCmdLineQueue = pCmdLineQueue->next;

#endif
}
//End of File
